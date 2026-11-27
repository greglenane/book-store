import { File } from "expo-file-system";
import { manipulateAsync, SaveFormat } from "expo-image-manipulator";
import { fetch } from "expo/fetch";

const DEFAULT_DETECTION_API_BASE_URL = "http://10.0.2.2:8000";

export const DETECTION_API_BASE_URL =
  process.env.EXPO_PUBLIC_DETECTION_API_BASE_URL ?? DEFAULT_DETECTION_API_BASE_URL;
export const DETECTION_TIMEOUT_MS = 30000;
export const TEXT_TIMEOUT_MS = 60000;

const cancelled = () => Object.assign(new Error("Text reading cancelled."), { name: "AbortError" });

const uploadImage = async (asset, { endpoint, source = "library", actions = [], timeoutMs, signal, label }) => {
  if (!asset?.uri) {
    throw new Error("A selected image is required before spine detection can run.");
  }
  if (signal?.aborted) throw cancelled();

  let prepared;
  try {
    // Library assets can be HEIC/AVIF even when the picker requests compression.
    // Decode and re-encode actual pixels; changing only the MIME type is insufficient.
    prepared = await manipulateAsync(asset.uri, actions, {
      format: SaveFormat.JPEG,
      compress: 0.95
    });
  } catch (error) {
    throw new Error("Couldn't prepare this photo for upload. Please choose it again or try another photo.", { cause: error });
  }

  const uploadFile = new File(prepared.uri);
  const body = new FormData();
  // SDK 58's Expo fetch reads File bytes; legacy { uri, name, type } parts are unsupported.
  body.append("image", uploadFile);
  body.append("source", source);

  const controller = new AbortController();
  const onAbort = () => controller.abort();
  signal?.addEventListener("abort", onAbort, { once: true });
  if (signal?.aborted) controller.abort();
  const timeout = setTimeout(() => controller.abort(), timeoutMs);
  let response;
  let responseText;
  try {
    if (signal?.aborted) throw cancelled();
    response = await fetch(`${DETECTION_API_BASE_URL}/image-processing/${endpoint}`, {
      method: "POST",
      body,
      signal: controller.signal
    });
    responseText = await response.text();
  } catch (error) {
    if (signal?.aborted) throw cancelled();
    if (controller.signal.aborted) {
      throw new Error(`${label} timed out after ${timeoutMs / 1000} seconds. Check that the detection service is running and your phone is on the same Wi-Fi as this computer.`);
    }
    throw Object.assign(new Error(`Cannot reach the detection service at ${DETECTION_API_BASE_URL}. Check the service and Wi-Fi connection.`, { cause: error }), { code: "SERVICE_UNREACHABLE" });
  } finally {
    clearTimeout(timeout);
    signal?.removeEventListener("abort", onAbort);
    // The manipulator creates a separate cache file. Never delete the original asset.
    try {
      await uploadFile.delete();
    } catch {
      // Cache cleanup must not hide detection results or upload errors.
    }
  }
  let payload = null;
  try {
    payload = responseText ? JSON.parse(responseText) : null;
  } catch (error) {
    payload = null;
  }

  if (!response.ok) {
    const error = new Error(typeof payload?.detail === "string" ? payload.detail : "Spine detection service unavailable.");
    error.status = response.status;
    throw error;
  }

  return payload;
};

export const detectBookSpines = (asset, source = "library", { signal } = {}) => uploadImage(asset, {
  endpoint: "spine-detections", source, timeoutMs: DETECTION_TIMEOUT_MS, signal, label: "Detection"
});

export const getSpineCrop = (box, imageSize) => {
  if (!box || ![box.x, box.y, box.width, box.height, imageSize?.width, imageSize?.height].every(Number.isFinite)
      || imageSize.width <= 0 || imageSize.height <= 0 || box.width <= 0 || box.height <= 0
      || box.x < 0 || box.y < 0 || box.x >= 1 || box.y >= 1) {
    throw new Error("This spine has invalid image coordinates.");
  }
  const originX = Math.floor(box.x * imageSize.width);
  const originY = Math.floor(box.y * imageSize.height);
  return {
    originX, originY,
    width: Math.max(1, Math.min(Math.round(box.width * imageSize.width), imageSize.width - originX)),
    height: Math.max(1, Math.min(Math.round(box.height * imageSize.height), imageSize.height - originY))
  };
};

export const readSpineText = async (asset, region, { signal } = {}) => {
  const crop = getSpineCrop(region.box, asset);
  const result = await uploadImage(asset, {
    endpoint: "spine-text", actions: [{ crop }], timeoutMs: TEXT_TIMEOUT_MS, signal, label: "Text reading"
  });
  if (!Array.isArray(result?.candidates) || result.candidates.some((candidate) =>
    typeof candidate.text !== "string" || !Number.isFinite(candidate.confidence)
    || candidate.confidence < 0 || candidate.confidence > 1)) {
    throw new Error("The text service returned an invalid result. Please try again.");
  }
  return result;
};
