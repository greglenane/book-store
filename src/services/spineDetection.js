import { File } from "expo-file-system";
import { manipulateAsync, SaveFormat } from "expo-image-manipulator";
import { fetch } from "expo/fetch";

const DEFAULT_DETECTION_API_BASE_URL = "http://10.0.2.2:8000";

export const DETECTION_API_BASE_URL =
  process.env.EXPO_PUBLIC_DETECTION_API_BASE_URL ?? DEFAULT_DETECTION_API_BASE_URL;
export const DETECTION_TIMEOUT_MS = 30000;

export const detectBookSpines = async (asset, source = "library") => {
  if (!asset?.uri) {
    throw new Error("A selected image is required before spine detection can run.");
  }

  let prepared;
  try {
    // Library assets can be HEIC/AVIF even when the picker requests compression.
    // Decode and re-encode actual pixels; changing only the MIME type is insufficient.
    prepared = await manipulateAsync(asset.uri, [], {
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
  const timeout = setTimeout(() => controller.abort(), DETECTION_TIMEOUT_MS);
  let response;
  let responseText;
  try {
    response = await fetch(`${DETECTION_API_BASE_URL}/image-processing/spine-detections`, {
      method: "POST",
      body,
      signal: controller.signal
    });
    responseText = await response.text();
  } catch (error) {
    if (controller.signal.aborted) {
      throw new Error("Detection timed out after 30 seconds. Check that the detection service is running and your phone is on the same Wi-Fi as this computer.");
    }
    throw new Error(`Cannot reach the detection service at ${DETECTION_API_BASE_URL}. Check the service and Wi-Fi connection.`, { cause: error });
  } finally {
    clearTimeout(timeout);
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
    throw new Error(payload?.detail || "Spine detection service unavailable.");
  }

  return payload;
};
