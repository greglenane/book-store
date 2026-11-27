import { readSpineText } from "./spineDetection.js";

// One request at a time keeps CPU and memory use bounded and makes cancellation predictable.
export const readDetectedSpines = async (asset, regions, {
  signal, onProgress = () => {}, readSpine = readSpineText
} = {}) => {
  const results = [];
  let wasCancelled = false;
  for (const region of regions) {
    if (signal?.aborted) break;
    try {
      const response = await readSpine(asset, region, { signal });
      if (signal?.aborted) break;
      results.push({ ...region, textStatus: response.candidates.length ? "read" : "empty",
        textCandidates: response.candidates, rawText: response.rawText,
        message: response.candidates.length ? "Candidate text — please check against the photo." : "No readable text found."
      });
    } catch (error) {
      if (signal?.aborted || error.name === "AbortError") { wasCancelled = true; break; }
      results.push({ ...region, textStatus: "error", textCandidates: [], message: error.message });
      onProgress([...results]);
      // A missing endpoint or OCR engine affects all spines. Keep boxes and completed results.
      if ([404, 503].includes(error.status) || error.code === "SERVICE_UNREACHABLE") {
        return { results, error: error.message, cancelled: false };
      }
      continue;
    }
    onProgress([...results]);
  }
  return { results, error: null, cancelled: wasCancelled || Boolean(signal?.aborted) };
};
