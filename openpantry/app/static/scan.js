// Barcode scanning that reads any orientation. Uses the native BarcodeDetector when the browser has it,
// otherwise ZXing with TRY_HARDER, which also tries the code turned 90 degrees and upside down.
const FORMATS = ["ean_13", "ean_8", "upc_a", "upc_e", "code_128"];
let stream = null, stopFlag = false, zxReader = null;

function zxHints() {
  const Z = window.ZXing, hints = new Map();
  hints.set(Z.DecodeHintType.TRY_HARDER, true);
  hints.set(Z.DecodeHintType.POSSIBLE_FORMATS, [Z.BarcodeFormat.EAN_13, Z.BarcodeFormat.EAN_8, Z.BarcodeFormat.UPC_A,
    Z.BarcodeFormat.UPC_E, Z.BarcodeFormat.CODE_128]);
  return hints;
}

export function stopScan() {
  stopFlag = true;
  if (zxReader) { try { zxReader.reset(); } catch (e) {} zxReader = null; }
  if (stream) { stream.getTracks().forEach((t) => t.stop()); stream = null; }
  const cam = document.getElementById("cam"); if (cam) cam.hidden = true;
}

// Calls onCode(digits) once, then closes the camera. Rejects with a readable message if the camera is unavailable.
export async function startScan(onCode) {
  const cam = document.getElementById("cam"), vid = document.getElementById("vid");
  stopFlag = false; cam.hidden = false;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: { ideal: "environment" } }, audio: false });
  } catch (e) { stopScan(); throw new Error("The camera is not available. Allow camera access, or type the barcode instead."); }
  vid.srcObject = stream; await vid.play().catch(() => {});
  const done = (raw) => { const d = String(raw).replace(/\D/g, ""); if (d && !stopFlag) { stopScan(); onCode(d); } };
  if ("BarcodeDetector" in window) {
    const det = new BarcodeDetector({ formats: FORMATS });
    (async function loop() {
      while (!stopFlag) {
        try { const r = await det.detect(vid); if (r.length) return done(r[0].rawValue); } catch (e) {}
        await new Promise((r) => setTimeout(r, 150));
      }
    })();
  } else {
    zxReader = new window.ZXing.BrowserMultiFormatReader(zxHints(), 150);
    zxReader.decodeFromStream(stream, vid, (res) => { if (res) done(res.getText()); });
  }
}

// Decode a barcode from a photo file. Works for rotated pictures too.
export async function scanPhoto(file) {
  if ("BarcodeDetector" in window) {
    try {
      const bmp = await createImageBitmap(file);
      const r = await new BarcodeDetector({ formats: FORMATS }).detect(bmp);
      if (r.length) return String(r[0].rawValue).replace(/\D/g, "");
    } catch (e) {}
  }
  const url = URL.createObjectURL(file);
  try {
    const res = await new window.ZXing.BrowserMultiFormatReader(zxHints()).decodeFromImageUrl(url);
    return res.getText().replace(/\D/g, "");
  } catch (e) { throw new Error("No barcode found in that photo. Try again closer, or type it in."); }
  finally { URL.revokeObjectURL(url); }
}
