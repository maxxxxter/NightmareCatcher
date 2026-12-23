// Rendert nightmarecatcher.svg in PNGs aller benötigten Größen (Chromium über Playwright).
// Nutzung: node assets/icon/render_png.js   danach: python assets/icon/build_ico.py
const { chromium } = require("playwright");
const { readFileSync, mkdirSync } = require("node:fs");
const { join } = require("node:path");

const here = __dirname;
const svg = readFileSync(join(here, "nightmarecatcher.svg"), "utf8");
const sizes = [16, 20, 24, 32, 40, 48, 64, 128, 256, 512];
mkdirSync(join(here, "png"), { recursive: true });

(async () => {
const browser = await chromium.launch();
for (const s of sizes) {
  const page = await browser.newPage({ viewport: { width: s, height: s } });
  const sized = svg.replace('width="256" height="256"', `width="${s}" height="${s}"`);
  await page.setContent(`<html><body style="margin:0;background:transparent">${sized}</body></html>`);
  await page.screenshot({ path: join(here, "png", `nightmarecatcher-${s}.png`), omitBackground: true });
  await page.close();
}
await browser.close();
console.log("PNGs geschrieben:", sizes.join(", "));
})();
