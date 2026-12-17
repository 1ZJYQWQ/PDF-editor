export const DARK_PAPER = [27, 28, 32];
export const DARK_INK = [226, 228, 234];

const SAT_TOL = 0.16;
const DIFF_TOL = 18;

const LIFT_BELOW = 80;

export function darkenImageData(data) {
  for (let i = 0; i < data.length; i += 4) {
    const r = data[i], g = data[i + 1], b = data[i + 2];
    const max = r > g ? (r > b ? r : b) : (g > b ? g : b);
    const min = r < g ? (r < b ? r : b) : (g < b ? g : b);
    const diff = max - min;
    const sat = max === 0 ? 0 : diff / max;

    const y = 0.299 * r + 0.587 * g + 0.114 * b;

    if (sat < SAT_TOL || diff <= DIFF_TOL) {

      const t = y / 255;
      data[i] = DARK_INK[0] + (DARK_PAPER[0] - DARK_INK[0]) * t;
      data[i + 1] = DARK_INK[1] + (DARK_PAPER[1] - DARK_INK[1]) * t;
      data[i + 2] = DARK_INK[2] + (DARK_PAPER[2] - DARK_INK[2]) * t;
    } else if (y < LIFT_BELOW) {

      const k = ((LIFT_BELOW - y) / LIFT_BELOW) * 0.45;
      data[i] = r + (255 - r) * k;
      data[i + 1] = g + (255 - g) * k;
      data[i + 2] = b + (255 - b) * k;
    }

  }
  return data;
}

export function applySmartDarkCanvas(canvas, ctx) {
  if (!canvas || !ctx || !(canvas.width > 0) || !(canvas.height > 0)) return false;
  try {
    const img = ctx.getImageData(0, 0, canvas.width, canvas.height);
    darkenImageData(img.data);
    ctx.putImageData(img, 0, 0);
    return true;
  } catch (e) {

    console.warn('深色模式像素处理失败：', e);
    return false;
  }
}
