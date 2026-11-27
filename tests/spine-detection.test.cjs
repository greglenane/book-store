const assert = require("node:assert/strict");
const { readFileSync } = require("node:fs");
const { registerHooks, stripTypeScriptTypes } = require("node:module");
const path = require("node:path");
const { after, before, beforeEach, test } = require("node:test");
const { pathToFileURL } = require("node:url");

const root = path.resolve(__dirname, "..");
const asModuleUrl = (source) => `data:text/javascript,${encodeURIComponent(source)}`;
const sdkSource = (file) => stripTypeScriptTypes(
  readFileSync(path.join(root, "node_modules/expo/src", file), "utf8")
);

const photoBytes = new Uint8Array([255, 216, 0, 10, 128, 255, 217]);
const state = {};
let detectBookSpines;
let apiUrl;
let timeoutMs;
let convertFormData;
let originalFormData;
let hooks;

before(async () => {
  // Use Expo's actual FormData patch and multipart encoder, including its File.bytes() branch.
  // Only the native file reader and network transport are replaced in these Node tests.
  const { installFormDataPatch } = await import(asModuleUrl(sdkSource("winter/FormData.ts")));
  class NativeFormData {
    constructor() {
      this._parts = [];
    }
  }
  originalFormData = globalThis.FormData;
  globalThis.FormData = installFormDataPatch(NativeFormData);
  const blobHelpers = asModuleUrl(sdkSource("utils/blobUtils.ts"));
  const encoder = sdkSource("winter/fetch/convertFormData.ts").replace(
    "'../../utils/blobUtils'", JSON.stringify(blobHelpers)
  );
  ({ convertFormDataAsync: convertFormData } = await import(asModuleUrl(encoder)));

  state.File = class {
    constructor(uri) {
      this.uri = uri;
      this.name = uri.split("/").pop();
      this.type = this.name.endsWith(".jpg") ? "image/jpeg" : "application/octet-stream";
    }
    async bytes() {
      return photoBytes;
    }
    async delete() {
      state.deleted.push(this.uri);
      if (state.cleanupError) throw new Error("Cache cleanup failed");
    }
  };
  globalThis[Symbol.for("book-store.upload-test")] = state;
  const nativeModules = asModuleUrl(`
    const state = globalThis[Symbol.for("book-store.upload-test")];
    export const File = state.File;
    export const fetch = (...args) => state.fetch(...args);
    export const manipulateAsync = (...args) => state.manipulate(...args);
    export const SaveFormat = { JPEG: "jpeg" };
  `);
  hooks = registerHooks({
    resolve(specifier, context, nextResolve) {
      if (["expo-file-system", "expo/fetch", "expo-image-manipulator"].includes(specifier)) {
        return { url: nativeModules, shortCircuit: true };
      }
      return nextResolve(specifier, context);
    }
  });
  ({ detectBookSpines, DETECTION_API_BASE_URL: apiUrl, DETECTION_TIMEOUT_MS: timeoutMs } = await import(
    pathToFileURL(path.join(root, "src/services/spineDetection.js")).href
  ));
});

beforeEach(() => {
  state.requests = [];
  state.conversions = [];
  state.deleted = [];
  state.cleanupError = false;
  state.manipulate = async (uri, actions, options) => {
    state.conversions.push({ uri, actions, options });
    return { uri: "file:///cache/upload.jpg", width: 4000, height: 3000 };
  };
  state.status = 200;
  state.response = JSON.stringify({ image: { width: 20, height: 10 }, regions: [] });
  state.fetch = async (url, options) => {
    const multipart = await convertFormData(options.body);
    state.requests.push({ url, options, multipart });
    return new Response(state.response, { status: state.status });
  };
});

after(() => {
  hooks?.deregister();
  globalThis.FormData = originalFormData;
  delete globalThis[Symbol.for("book-store.upload-test")];
});

test("camera upload encodes the prepared JPEG bytes, filename, MIME type, and source", async () => {
  const result = await detectBookSpines({ uri: "file:///photos/shelf.jpg" }, "camera");
  assert.deepEqual(result.regions, []);
  assert.equal(state.requests.length, 1);
  const { url, options, multipart } = state.requests[0];
  assert.equal(url, `${apiUrl}/image-processing/spine-detections`);
  assert.equal(options.method, "POST");
  assert.ok(options.body.get("image") instanceof state.File);
  assert.equal(options.headers, undefined); // Let fetch add the multipart boundary.
  const bytes = Buffer.from(multipart.body);
  assert.ok(bytes.includes(Buffer.from(photoBytes)));
  assert.match(bytes.toString(), /name="image"; filename="upload.jpg"/);
  assert.match(bytes.toString(), /content-type: image\/jpeg/);
  assert.match(bytes.toString(), /name="source"\r\n\r\ncamera\r\n/);
  assert.ok(bytes.toString().endsWith(`--${multipart.boundary}--\r\n`));
});

test("library PNG uploads are converted to JPEG and retain the default source", async () => {
  await detectBookSpines({ uri: "file:///photos/shelf.png" });
  const text = Buffer.from(state.requests[0].multipart.body).toString();
  assert.match(text, /content-type: image\/jpeg/);
  assert.match(text, /name="source"\r\n\r\nlibrary\r\n/);
});

test("missing image is rejected before making a request", async () => {
  await assert.rejects(detectBookSpines(null), /selected image is required/);
  await assert.rejects(detectBookSpines({}), /selected image is required/);
  assert.equal(state.requests.length, 0);
  assert.equal(state.conversions.length, 0);
});

test("backend model-unavailable error is shown to the user", async () => {
  state.status = 503;
  state.response = JSON.stringify({ detail: "Model file not found" });
  await assert.rejects(
    detectBookSpines({ uri: "file:///photos/shelf.jpg" }), /Model file not found/
  );
});

test("non-JSON service errors use a readable fallback", async () => {
  state.status = 502;
  state.response = "Bad Gateway";
  await assert.rejects(
    detectBookSpines({ uri: "file:///photos/shelf.jpg" }), /Spine detection service unavailable/
  );
});

test("an interrupted upload propagates the network error", async () => {
  state.fetch = async () => { throw new Error("Network request failed"); };
  await assert.rejects(
    detectBookSpines({ uri: "file:///photos/shelf.jpg" }), /Cannot reach the detection service/
  );
});

test("a stalled detection request aborts and gives a useful timeout message", async (context) => {
  context.mock.timers.enable({ apis: ["setTimeout"] });
  state.fetch = async (_url, options) => new Promise((_resolve, reject) => {
    options.signal.addEventListener("abort", () => reject(new Error("Aborted")), { once: true });
  });
  const request = detectBookSpines({ uri: "file:///photos/shelf.jpg" });
  const rejected = assert.rejects(request, /Detection timed out after 30 seconds/);
  await Promise.resolve(); // The async image conversion completes before the upload timer starts.
  context.mock.timers.tick(timeoutMs);
  await rejected;
  assert.deepEqual(state.deleted, ["file:///cache/upload.jpg"]);
});

test("HEIC and AVIF library assets upload the converted JPEG rather than the original", async () => {
  for (const extension of ["HEIC", "heif", "avif"]) {
    const uri = `file:///photos/IMG_1234.${extension}`;
    await detectBookSpines({ uri, mimeType: `image/${extension.toLowerCase()}`, fileName: `IMG_1234.${extension}` });
    const converted = state.conversions.at(-1);
    assert.equal(converted.uri, uri);
    assert.deepEqual(converted.actions, []); // Preserve the full image; no crop or resize.
    assert.deepEqual(converted.options, { format: "jpeg", compress: 0.95 });
    const uploaded = state.requests.at(-1).options.body.get("image");
    assert.equal(uploaded.uri, "file:///cache/upload.jpg");
    assert.equal(uploaded.type, "image/jpeg");
    assert.ok(!state.deleted.includes(uri));
  }
});

test("preparation failures give a readable error without starting an upload", async () => {
  state.manipulate = async () => { throw new Error("Native image decoding failed"); };
  await assert.rejects(
    detectBookSpines({ uri: "file:///photos/IMG_1234.HEIC" }), /Couldn't prepare this photo for upload/
  );
  assert.equal(state.requests.length, 0);
  assert.deepEqual(state.deleted, []);
});

test("temporary JPEG is cleaned up after success and server errors", async () => {
  await detectBookSpines({ uri: "file:///photos/shelf.jpg" });
  assert.deepEqual(state.deleted, ["file:///cache/upload.jpg"]);
  state.status = 503;
  state.response = JSON.stringify({ detail: "Model unavailable" });
  await assert.rejects(detectBookSpines({ uri: "file:///photos/shelf.jpg" }), /Model unavailable/);
  assert.deepEqual(state.deleted, ["file:///cache/upload.jpg", "file:///cache/upload.jpg"]);
});

test("cache cleanup failures do not hide successful detection results", async () => {
  state.cleanupError = true;
  const result = await detectBookSpines({ uri: "file:///photos/shelf.jpg" });
  assert.deepEqual(result.regions, []);
});
