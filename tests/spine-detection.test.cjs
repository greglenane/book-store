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
let readSpineText;
let getSpineCrop;
let readDetectedSpines;
let apiUrl;
let timeoutMs;
let textTimeoutMs;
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
  ({ detectBookSpines, readSpineText, getSpineCrop, DETECTION_API_BASE_URL: apiUrl, DETECTION_TIMEOUT_MS: timeoutMs, TEXT_TIMEOUT_MS: textTimeoutMs } = await import(
    pathToFileURL(path.join(root, "src/services/spineDetection.js")).href
  ));
  ({ readDetectedSpines } = await import(pathToFileURL(path.join(root, "src/services/spineText.js")).href));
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

const textResponse = (text = "The Hobbit") => ({
  candidates: [{ text, confidence: 0.9, rotation: 90 }], rawText: text,
  selectedRotation: 90, processingMs: 10, engine: "easyocr-english"
});
const region = (id) => ({ id, confidence: 0.95, box: { x: 0.1, y: 0.2, width: 0.2, height: 0.6 } });
const photo = { uri: "file:///photos/shelf.jpg", width: 4000, height: 3000 };

test("text reading uploads a JPEG crop rather than the full shelf image", async () => {
  state.response = JSON.stringify(textResponse());
  const result = await readSpineText(photo, region("spine-7"));
  assert.equal(state.requests[0].url, `${apiUrl}/image-processing/spine-text`);
  assert.deepEqual(state.conversions[0].actions, [{ crop: { originX: 400, originY: 600, width: 800, height: 1800 } }]);
  assert.equal(result.candidates[0].text, "The Hobbit");
  assert.deepEqual(state.deleted, ["file:///cache/upload.jpg"]);
});

test("crop coordinates clamp to image edges and reject invalid inputs", () => {
  assert.deepEqual(getSpineCrop({ x: 0.99, y: 0.99, width: 0.1, height: 0.1 }, { width: 100, height: 200 }),
    { originX: 99, originY: 198, width: 1, height: 2 });
  for (const box of [null, { x: -1 }, { x: 1, y: 0, width: 1, height: 1 }, { x: NaN, y: 0, width: 1, height: 1 }]) {
    assert.throws(() => getSpineCrop(box, photo), /invalid image coordinates/);
  }
});

test("malformed text responses are rejected rather than displayed as valid text", async () => {
  state.response = JSON.stringify({ candidates: [{ text: "title", confidence: 1.5 }] });
  await assert.rejects(readSpineText(photo, region("spine-1")), /invalid result/);
});

test("cancelled OCR upload aborts the request and cleans the temporary crop", async () => {
  const controller = new AbortController();
  state.fetch = async (_url, options) => new Promise((_resolve, reject) => {
    options.signal.addEventListener("abort", () => reject(new Error("Aborted")), { once: true });
  });
  const request = readSpineText(photo, region("spine-1"), { signal: controller.signal });
  const rejected = assert.rejects(request, { name: "AbortError" });
  await Promise.resolve();
  controller.abort();
  await rejected;
  assert.deepEqual(state.deleted, ["file:///cache/upload.jpg"]);
});

test("OCR processes regions sequentially and preserves box identities and partial progress", async () => {
  const regions = [region("spine-7"), region("spine-2"), region("spine-9")];
  const snapshots = [];
  let active = 0;
  const outcome = await readDetectedSpines(photo, regions, {
    onProgress: (results) => snapshots.push(results),
    readSpine: async (_photo, spine) => {
      assert.equal(++active, 1);
      await Promise.resolve();
      active--;
      return textResponse(spine.id);
    }
  });
  assert.deepEqual(outcome.results.map((result) => result.id), regions.map((spine) => spine.id));
  assert.deepEqual(snapshots.map((rows) => rows.length), [1, 2, 3]);
  assert.equal(snapshots[0].length, 1);
  assert.deepEqual(outcome.results[0].box, regions[0].box);
});

test("one OCR failure does not lose completed results or stop other spines", async () => {
  let count = 0;
  const outcome = await readDetectedSpines(photo, [region("a"), region("b"), region("c")], {
    readSpine: async () => {
      if (++count === 2) throw new Error("Unreadable crop");
      return textResponse();
    }
  });
  assert.deepEqual(outcome.results.map((result) => result.textStatus), ["read", "error", "read"]);
  assert.equal(outcome.error, null);
});

test("an unavailable OCR engine stops further attempts and retains completed results", async () => {
  let count = 0;
  const outcome = await readDetectedSpines(photo, [region("a"), region("b"), region("c")], {
    readSpine: async () => {
      if (++count === 2) throw Object.assign(new Error("Text reader unavailable"), { status: 503 });
      return textResponse();
    }
  });
  assert.equal(count, 2);
  assert.equal(outcome.results[0].textCandidates[0].text, "The Hobbit");
  assert.equal(outcome.error, "Text reader unavailable");
});

test("stop reading retains completed text and never starts another spine", async () => {
  const controller = new AbortController();
  let count = 0;
  const outcome = await readDetectedSpines(photo, [region("a"), region("b")], {
    signal: controller.signal,
    readSpine: async () => { count++; return textResponse(); },
    onProgress: () => controller.abort()
  });
  assert.equal(count, 1);
  assert.equal(outcome.results.length, 1);
  assert.equal(outcome.cancelled, true);
});

test("empty OCR results are shown as unreadable rather than a request failure", async () => {
  const outcome = await readDetectedSpines(photo, [region("a")], {
    readSpine: async () => ({ candidates: [], rawText: "" })
  });
  assert.equal(outcome.results[0].textStatus, "empty");
  assert.deepEqual(outcome.results[0].textCandidates, []);
});

test("OCR has a bounded 60-second timeout rather than the shorter detector timeout", async (context) => {
  context.mock.timers.enable({ apis: ["setTimeout"] });
  let requestSignal;
  state.fetch = async (_url, options) => new Promise((_resolve, reject) => {
    requestSignal = options.signal;
    options.signal.addEventListener("abort", () => reject(new Error("Aborted")), { once: true });
  });
  const request = readSpineText(photo, region("a"));
  const rejected = assert.rejects(request, /Text reading timed out after 60 seconds/);
  await Promise.resolve();
  context.mock.timers.tick(timeoutMs);
  assert.equal(requestSignal.aborted, false);
  context.mock.timers.tick(textTimeoutMs - timeoutMs);
  await rejected;
  assert.deepEqual(state.deleted, ["file:///cache/upload.jpg"]);
});

test("cancellation during crop preparation never starts an upload and cleans the crop", async () => {
  let finishPreparation;
  state.manipulate = () => new Promise((resolve) => { finishPreparation = resolve; });
  const controller = new AbortController();
  const request = readSpineText(photo, region("a"), { signal: controller.signal });
  const rejected = assert.rejects(request, { name: "AbortError" });
  controller.abort();
  finishPreparation({ uri: "file:///cache/upload.jpg", width: 800, height: 1800 });
  await rejected;
  assert.equal(state.requests.length, 0);
  assert.deepEqual(state.deleted, ["file:///cache/upload.jpg"]);
});

test("loss of the service connection stops subsequent spines without losing earlier text", async () => {
  let count = 0;
  const outcome = await readDetectedSpines(photo, [region("a"), region("b"), region("c")], {
    readSpine: async () => {
      if (++count === 2) throw Object.assign(new Error("Service disconnected"), { code: "SERVICE_UNREACHABLE" });
      return textResponse();
    }
  });
  assert.equal(count, 2);
  assert.equal(outcome.results[0].textCandidates[0].text, "The Hobbit");
  assert.equal(outcome.error, "Service disconnected");
});
