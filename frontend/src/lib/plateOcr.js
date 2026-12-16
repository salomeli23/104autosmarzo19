/**
 * Lector de placas dentro del navegador (Tesseract.js): no usa claves ni servicios de pago.
 * 1) Busca la zona amarilla de la placa (placas de Colombia) y la lee como una sola línea.
 * 2) Si no la encuentra, lee toda la foto y busca algo con forma de placa.
 * Devuelve { plate, confianza } o { plate: null }.
 */
let workerPromise = null;

const getWorker = async () => {
    if (!workerPromise) {
        workerPromise = (async () => {
            const { createWorker } = await import('tesseract.js');
            const worker = await createWorker('eng');
            await worker.setParameters({ tessedit_char_whitelist: 'ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 -' });
            return worker;
        })().catch((e) => { workerPromise = null; throw e; });
    }
    return workerPromise;
};

const loadImage = (src) => new Promise((resolve, reject) => {
    const img = new Image();
    img.onload = () => resolve(img);
    img.onerror = reject;
    img.src = src;
});

// Letras y números que el lector suele confundir
const TO_LETTER = { 0: 'O', 1: 'I', 2: 'Z', 4: 'A', 5: 'S', 6: 'G', 7: 'T', 8: 'B' };
const TO_DIGIT = { O: '0', Q: '0', D: '0', I: '1', L: '1', T: '7', Z: '2', S: '5', B: '8', G: '6', A: '4' };
const fixAt = (ch, wantLetter) => {
    if (wantLetter) return /[A-Z]/.test(ch) ? ch : (TO_LETTER[ch] || null);
    return /[0-9]/.test(ch) ? ch : (TO_DIGIT[ch] || null);
};
// Patrones: carro ABC123, moto ABC12D
const PATTERNS = [[1, 1, 1, 0, 0, 0], [1, 1, 1, 0, 0, 1]];

export const extractPlate = (rawText) => {
    const text = String(rawText || '').toUpperCase();
    const chunks = text.split(/\n/).map(l => l.replace(/[^A-Z0-9]/g, '')).filter(Boolean);
    chunks.push(text.replace(/[^A-Z0-9]/g, ''));
    let best = null;
    for (const chunk of chunks) {
        for (let i = 0; i + 6 <= chunk.length; i++) {
            const win = chunk.slice(i, i + 6);
            for (const pat of PATTERNS) {
                let out = '';
                let fixes = 0;
                for (let k = 0; k < 6; k++) {
                    const c = fixAt(win[k], pat[k] === 1);
                    if (!c) { out = null; break; }
                    if (c !== win[k]) fixes++;
                    out += c;
                }
                if (out && (!best || fixes < best.fixes)) best = { plate: out, fixes };
            }
        }
    }
    return best;
};

// Zona amarilla más grande (la placa), en coordenadas de la imagen original
const findYellowBox = (img) => {
    const W = 480;
    const k = W / img.width;
    const H = Math.max(1, Math.round(img.height * k));
    const c = document.createElement('canvas');
    c.width = W; c.height = H;
    const g = c.getContext('2d', { willReadFrequently: true });
    g.drawImage(img, 0, 0, W, H);
    const { data } = g.getImageData(0, 0, W, H);
    const cols = new Array(W).fill(0);
    const rows = new Array(H).fill(0);
    let total = 0;
    for (let y = 0; y < H; y++) {
        for (let x = 0; x < W; x++) {
            const i = (y * W + x) * 4;
            const r = data[i], gg = data[i + 1], b = data[i + 2];
            if (r > 140 && gg > 110 && b < 110 && r - b > 70 && gg - b > 50 && Math.abs(r - gg) < 90) {
                cols[x]++; rows[y]++; total++;
            }
        }
    }
    if (total < W * H * 0.004) return null;
    const run = (arr, min) => {
        let bestS = -1, bestE = -1, s = -1, sum = 0, bestSum = 0;
        arr.forEach((v, i) => {
            if (v >= min) { if (s < 0) { s = i; sum = 0; } sum += v; }
            if ((v < min || i === arr.length - 1) && s >= 0) {
                const e = v >= min ? i : i - 1;
                if (sum > bestSum) { bestSum = sum; bestS = s; bestE = e; }
                s = -1;
            }
        });
        return bestS < 0 ? null : [bestS, bestE];
    };
    const xr = run(cols, Math.max(2, Math.max(...cols) * 0.25));
    const yr = run(rows, Math.max(2, Math.max(...rows) * 0.25));
    if (!xr || !yr) return null;
    const pad = 4;
    const x0 = Math.max(0, xr[0] - pad), x1 = Math.min(W - 1, xr[1] + pad);
    const y0 = Math.max(0, yr[0] - pad), y1 = Math.min(H - 1, yr[1] + pad);
    const w = x1 - x0, h = y1 - y0;
    if (w < 20 || h < 8 || w / h < 1.3 || w / h > 7) return null;
    return { x: x0 / k, y: y0 / k, w: w / k, h: h / k };
};

// Recorta, agranda y pasa a blanco y negro para que el lector vea mejor los caracteres
const cropForOcr = (img, box) => {
    const targetH = 140;
    const s = targetH / box.h;
    const c = document.createElement('canvas');
    c.width = Math.round(box.w * s); c.height = targetH;
    const g = c.getContext('2d', { willReadFrequently: true });
    g.drawImage(img, box.x, box.y, box.w, box.h, 0, 0, c.width, c.height);
    const d = g.getImageData(0, 0, c.width, c.height);
    let sum = 0;
    for (let i = 0; i < d.data.length; i += 4) sum += (d.data[i] + d.data[i + 1] + d.data[i + 2]) / 3;
    const mean = sum / (d.data.length / 4);
    for (let i = 0; i < d.data.length; i += 4) {
        const v = (d.data[i] + d.data[i + 1] + d.data[i + 2]) / 3 < mean * 0.75 ? 0 : 255;
        d.data[i] = d.data[i + 1] = d.data[i + 2] = v;
    }
    g.putImageData(d, 0, 0);
    return c;
};

export const readPlateFromPhoto = async (dataUrl) => {
    const worker = await getWorker();
    const img = await loadImage(dataUrl);
    const box = findYellowBox(img);
    if (box) {
        await worker.setParameters({ tessedit_pageseg_mode: '7' });
        const { data } = await worker.recognize(cropForOcr(img, box));
        const found = extractPlate(data.text);
        if (found) return { plate: found.plate, confianza: found.fixes === 0 && data.confidence > 70 ? 'alta' : 'media' };
    }
    await worker.setParameters({ tessedit_pageseg_mode: '11' });
    const { data } = await worker.recognize(dataUrl);
    const found = extractPlate(data.text);
    return found ? { plate: found.plate, confianza: found.fixes === 0 ? 'media' : 'baja' } : { plate: null };
};
