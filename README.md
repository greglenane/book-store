# book-store

Mobile app prototype for capturing shelf photos and turning them into personalized book recommendations.

## Getting started

The mobile app uses Expo SDK 58, React Native 0.88, and React 19.3. Use an Expo Go build that supports SDK 58. Node.js 24 LTS is used for local development.

1. Install dependencies with `npm ci`.
2. Start the Expo Go dev server with `npm run start:go`.
3. Connect your phone and computer to the same Wi-Fi network.
4. Scan the terminal QR code with the iPhone Camera app and open the link in Expo Go.

In Windows PowerShell, use `npm.cmd` and `npx.cmd` if script execution policy blocks `npm.ps1` or `npx.ps1`.

After upgrading from SDK 54, stop the old dev server with Ctrl+C, then restart with a cleared cache:

```powershell
npm.cmd run start:go -- --clear
```

The camera, photo-library picker, and image preview can be reviewed without starting the Python API. For a first walkthrough:

- Capture a shelf photo and confirm that the preview appears.
- Choose an existing photo and confirm that it replaces the preview.
- Cancel the picker and confirm the app remains usable.
- Deny camera access and confirm the app explains the required permission.

Book detection and English text reading run in the local Python service. Download the detector and OCR models once using the setup below; their weights are not included in Git. Both features work in Expo Go without an Apple Developer membership. Goodreads matching and recommendations are planned, not implemented.

## Development commands

- `npm run start:go`: start explicitly in Expo Go mode.
- `npm run start`: start Expo with development-client support.
- `npm run android`: build and launch Android locally; requires Android development tools.
- `npm run ios`: build and launch iOS locally; requires macOS and Xcode.
- `npm run check:deps`: check installed versions against the Expo SDK requirements.
- `npm test`: run upload and sequential OCR workflow tests with Node.js 24. These use Expo's installed multipart encoder, with native image conversion, file reading, and network transport replaced for testing.
- `npx expo-doctor`: check project configuration and native-library compatibility.
- `npx expo export --platform ios --output-dir dist/ios`: verify the iOS JavaScript bundle and Hermes bytecode compile; this does not test device behavior.

The generated Android project is tracked in Git and was regenerated for SDK 58. After native configuration or SDK changes, regenerate it with `npx expo prebuild --platform android --clean --no-install` before building, and review the resulting diff. This command replaces generated Android files; keep native customizations in config plugins.

Expo Doctor currently reports two known warnings: tracked native files require explicit Prebuild synchronization, and `@react-native-ml-kit/text-recognition` is marked untested on the New Architecture. Native OCR compatibility still needs device testing after this upgrade.

## Connect the detection API

Photo uploads use `expo-file-system`'s `File` with `expo/fetch`. SDK 58 does not support the older `{ uri, name, type }` object as a multipart file part. Before upload, the app re-encodes the full photo as a temporary JPEG at 95% quality without cropping or resizing. This lets iPhone HEIC/HEIF and AVIF library selections use the same API as camera photos. The original library photo is unchanged, and the temporary JPEG is removed after the request. The upload tests cover conversion requests, multipart bytes and metadata, image source, cleanup, and failure responses; native codec behavior still needs testing on the phone.

Start the Python API using the instructions below before testing **Detect Book Spines**. Without it, the intake preview still works, but detection will report a service error. With no downloaded model, the service explains how to install the weights. Requests time out after 30 seconds instead of leaving the app indefinitely busy.

The Android emulator uses `http://10.0.2.2:8000` for the detector API by default. For a physical device, set `EXPO_PUBLIC_DETECTION_API_BASE_URL` to your computer's LAN URL before starting Expo.

For example, replace the address below with your computer's Wi-Fi IPv4 address, keep the phone on the same network, and allow the API through Windows Firewall if prompted:

```powershell
$env:EXPO_PUBLIC_DETECTION_API_BASE_URL = "http://192.168.1.100:8000"
npm.cmd run start:go -- --clear
```

## Current milestone

The first implemented flow is image intake:
- take a shelf photo in-app
- choose a shelf photo from the device library
- preview the selected image
- upload the full selected image to a local spine-detection API
- render returned spine boxes over the preview
- crop each detected spine and send the crop to the local text-reading API
- display candidate text beside the same numbered box, with progress and cancellation

## Image processing direction

The current processing direction is ML object detection for individual book spines. Instead of running OCR over the whole shelf image, the target pipeline is:

```text
shelf photo -> spine detection boxes -> per-spine OCR -> book metadata matching
```

See [docs/ml-spine-detection.md](docs/ml-spine-detection.md) for the proposed detector contract, backend API shape, and data collection plan.

## Image processing API

Set up the Python 3.12 service with [uv](https://docs.astral.sh/uv/) from the repository root:

```powershell
uv venv --python 3.12 services/image-processing/.venv-detector
uv pip install --python services/image-processing/.venv-detector/Scripts/python.exe -r services/image-processing/requirements-dev.txt
& .\services\image-processing\.venv-detector\Scripts\python.exe services/image-processing/download_model.py
& .\services\image-processing\.venv-detector\Scripts\python.exe services/image-processing/download_ocr_models.py
```

Run the API from the repository root in a separate terminal:

```powershell
& .\services\image-processing\.venv-detector\Scripts\python.exe -m uvicorn app.main:app --app-dir services/image-processing --host 0.0.0.0 --port 8000
```

Check `http://<computer-ip>:8000/health` in Safari on the iPhone; it should show `{"status":"ok"}`. Then restart Expo with `npm.cmd run start:go -- --clear`. Confirm the app's **Detection service** address uses the computer's LAN IP, not `10.0.2.2`. If Safari cannot connect, check Wi-Fi, Windows Firewall, and the API terminal.

The default model runs locally on CPU. A rotated pass helps horizontal stacks, and overlapping crops are added only when books appear small. Duplicate removal combines overlap and aligned-fragment checks; fragments at internal crop edges are discarded. This is an initial pretrained baseline: missed, partial, and duplicate boxes still occur, especially on angled or crowded shelves. The local photos are unlabeled, so no accuracy metric is claimed. Start with one close, straight-on row of books. Photos sent from the app are processed in memory, not uploaded to a third-party inference service.

Model attribution, pinned version, download checksum, and configuration are in [services/image-processing/models/README.md](services/image-processing/models/README.md). For later custom training, annotate the local photos and use:

```powershell
cd services/image-processing
.\.venv-detector\Scripts\python.exe validate_dataset.py
.\.venv-detector\Scripts\python.exe train.py
```

Set `BOOK_SPINE_BACKEND=yolo` before starting the API to use the resulting `models/book-spine-detector.pt` instead of the pretrained ONNX model.

## Text reading (OCR)

Spine detection finds the rectangular region occupied by each book. OCR (optical character recognition) reads text from those regions so titles and authors can later be matched to book records.

Tap **Detect and Read Books**. The app first draws the spine boxes, then sends one JPEG crop at a time to `POST /image-processing/spine-text`. It uses the image dimensions returned by detection so crop coordinates agree with the uploaded photo. EasyOCR runs locally on CPU, tries four whole-crop rotations, selects one coherent reading orientation, and returns candidate text with separate OCR confidence. Titles and authors are not matched to a catalog or inferred from partial words.

Rows appear progressively and retain the numbering of the photo overlay. **Stop Text Reading** aborts the phone's request and stops further crops; detection boxes and completed text remain. An OCR computation already running on the computer may finish its current crop. One unreadable spine does not clear other results. A missing OCR endpoint or model stops further attempts and leaves the detection results available. Choosing a different photo is disabled during a scan to avoid mixing results between images.

Initial model loading and large/angled crops can take several seconds per book; a whole shelf may take minutes. A crop has a 60-second request timeout, separate from the 30-second detector timeout. English is the initial supported recognition language. Stylized lettering, glare, angled boxes, and neighboring books can cause mistakes; confidence is not a guarantee of correct text. The UI shows raw candidates for review rather than claiming book identification. No external inference account is required, and requests do not upload photos to a third-party OCR service. OCR weights must be installed explicitly; the API does not download them during requests.

From `services/image-processing`, review real text on a local photo with:

```powershell
.\.venv-detector\Scripts\python.exe preview_text.py datasets/book-spines/images/val/10.jpeg --limit 5
```

The review JSON is saved under the ignored `runs/` directory. To run all backend tests including actual English OCR on generated title/author text in four orientations:

```powershell
$env:BOOK_STORE_RUN_OCR_INTEGRATION = "1"
.\.venv-detector\Scripts\python.exe -m pytest tests -q
```

Normal backend test runs skip those four real-model checks so they remain fast and do not require OCR weights. Real shelf-photo checks are manual validation, not a measured accuracy benchmark.

## Optional native development builds

The old `src/services/spineRecognition.js` ML Kit experiment remains for reference; the app no longer imports it. Native OCR is not required by the current server-based flow.

The `development` profile in `eas.json` prepares an internal iPhone build with a development client. The proposed iOS bundle identifier is `com.greglenane.bookstore`. This configuration is not a compiled or signed app; no cloud build has been submitted.

Installing this cloud build on a physical iPhone requires an Expo account, paid Apple Developer membership, and device registration. On this Windows computer, a local iOS build is not available. A Mac with Xcode can alternatively build for a connected iPhone using personal-team signing. See [Expo's build options](https://docs.expo.dev/develop/development-builds/introduction/).

If those prerequisites are available later, the setup sequence is:

```powershell
npx.cmd --yes eas-cli@latest login
npx.cmd --yes eas-cli@latest init
npx.cmd --yes eas-cli@latest device:create
npx.cmd --yes eas-cli@latest build --platform ios --profile development
npm.cmd run start:dev
```

Follow credential and device-registration prompts in the CLI rather than putting passwords or certificates in the repository. `.easignore` excludes the Python service and local shelf-photo dataset from native build uploads. For a local detection API, copy `.env.example` to `.env.local`, replace the example address with your computer's Wi-Fi IPv4 address, and restart Metro.

Use Android locally with:

```powershell
npx expo run:android
```

On iOS, you will need a macOS build environment to create the native app after adding the module.

## Next session: tune spine detection and text reading

Requested on November 27, 2026: prioritize improving/tweaking spine detection and OCR in the next session. The current camera and photo-library flow, spine boxes, and local English text reading are working on the iPhone, but recognition quality still needs refinement.

- Review representative photos with manual book counts and expected title/author text before changing settings.
- Improve missed, duplicate, and partial spine boxes, including angled and crowded shelves.
- Improve crop accuracy, neighboring-book text leakage, rotation selection, confidence filtering, and title/author readability.
- Compare quality and reading time against the current baseline; preserve working camera/library uploads, progressive results, cancellation, and failure handling.

Resume with the Python API and Expo running in separate terminals. An old startup message in a log does not confirm that the API is still running; verify `/health` from the phone. Keep OCR output labeled as candidate text until book metadata matching is implemented.

## Later steps

- collect and label shelf photos for a one-class `book_spine` detector
- train the first `services/image-processing/models/book-spine-detector.pt` model
- review candidate text and tune OCR on held-out shelf photos
- match title and author candidates to book metadata
- match detected books against Goodreads history
