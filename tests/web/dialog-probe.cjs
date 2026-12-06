const path = require("node:path");
const { chromium } = require(path.resolve(process.argv[2]));

(async () => {
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1200, height: 800 } });
  await page.goto("file://" + path.resolve(__dirname, "dialog.html"));
  await page.waitForFunction(() => window.Alpine !== undefined);
  await page.waitForTimeout(150);
  await page.click("#trigger");
  await page.waitForTimeout(120);
  const report = await page.evaluate(() => {
    const dialog = document.querySelector("dialog.ui-dialog");
    const panel = dialog.querySelector(".ui-dialog-panel");
    const d = dialog.getBoundingClientRect();
    const p = panel.getBoundingClientRect();
    const cs = getComputedStyle(dialog);
    return {
      viewport: { w: innerWidth, h: innerHeight },
      dialog: { x: d.x, y: d.y, w: d.width, h: d.height },
      panel: { x: p.x, y: p.y, w: p.width, h: p.height },
      dialogStyle: {
        position: cs.position,
        inset: cs.inset,
        display: cs.display,
        placeItems: cs.placeItems,
        margin: cs.margin,
        transform: cs.transform,
      },
      panelCenterOffset: {
        dx: p.x + p.width / 2 - innerWidth / 2,
        dy: p.y + p.height / 2 - innerHeight / 2,
      },
    };
  });
  console.log(JSON.stringify(report, null, 2));
  await browser.close();
})().catch(error => {
  console.error(error);
  process.exit(1);
});
