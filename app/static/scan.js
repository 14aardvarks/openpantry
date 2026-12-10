// Barcode scanning that reads any orientation. Uses the native BarcodeDetector when the browser has it,
// otherwise ZXing with TRY_HARDER, which also tries the code turned 90 degrees and upside down.
const FORMATS = ["ean_13", "ean_8", "upc_a", "upc_e", "code_128"];
let stream = null, stopFlag = false, zxReader = null;

function zxHints(hard) {
  const Z = window.ZXing, hints = new Map();
  if (hard) hints.set(Z.DecodeHintType.TRY_HARDER, true);
  hints.set(Z.DecodeHintType.POSSIBLE_FORMATS, [Z.BarcodeFormat.EAN_13, Z.BarcodeFormat.EAN_8, Z.BarcodeFormat.UPC_A,
    Z.BarcodeFormat.UPC_E, Z.BarcodeFormat.CODE_128]);
  return hints;
}

// ZXing in TRY_HARDER mode misses codes on live video frames, so frames are decoded in the plain mode instead,
// upright and turned 90 degrees, which also catches a code held sideways.
function frameDecoder() {
  const Z = window.ZXing, reader = new Z.MultiFormatReader();
  reader.setHints(zxHints(false));
  const up = document.createElement("canvas"), side = document.createElement("canvas");
  const read = (cv) => reader.decodeWithState(new Z.BinaryBitmap(new Z.HybridBinarizer(new Z.HTMLCanvasElementLuminanceSource(cv))));
  return (video) => {
    const w = video.videoWidth, h = video.videoHeight; if (!w || !h) return null;
    const k = Math.min(1, 1280 / Math.max(w, h)), cw = Math.round(w * k), ch = Math.round(h * k);
    up.width = cw; up.height = ch; up.getContext("2d").drawImage(video, 0, 0, cw, ch);
    try { return read(up).getText(); } catch (e) {}
    side.width = ch; side.height = cw;
    const c = side.getContext("2d"); c.save(); c.translate(ch, 0); c.rotate(Math.PI / 2); c.drawImage(video, 0, 0, cw, ch); c.restore();
    try { return read(side).getText(); } catch (e) {}
    return null;
  };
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
    let dec = null;
    const det = new BarcodeDetector({ formats: FORMATS });
    (async function loop() {
      while (!stopFlag) {
        try { const r = await det.detect(vid); if (r.length) return done(r[0].rawValue); } catch (e) {}
        if (window.ZXing) { const t = (dec = dec || frameDecoder())(vid); if (t) return done(t); }  // backup when the native detector misses
        await new Promise((r) => setTimeout(r, 150));
      }
    })();
  } else {
    const dec = frameDecoder();
    (async function loop() {
      while (!stopFlag) {
        const t = dec(vid); if (t) return done(t);
        await new Promise((r) => setTimeout(r, 120));
      }
    })();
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
    for (const hard of [false, true]) {
      try { return (await new window.ZXing.BrowserMultiFormatReader(zxHints(hard)).decodeFromImageUrl(url)).getText().replace(/\D/g, ""); } catch (e) {}
    }
    throw new Error("x");
  } catch (e) { throw new Error("No barcode found in that photo. Try again closer, or type it in."); }
  finally { URL.revokeObjectURL(url); }
}
