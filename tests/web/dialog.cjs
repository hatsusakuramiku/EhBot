/* The confirmation dialog in a real browser (R124).
 *
 * Run with: node tests/web/dialog.cjs <path-to-playwright>
 *
 * Why a browser: the defect this guards was pure rendering. `.ui-dialog` set
 * `display: grid`, and an author rule beats the UA sheet's
 * `dialog:not([open]) { display: none }`, so every confirmation was laid out
 * inline at the top-left of its page while `close()` did nothing -- the element
 * was never open. jsdom cannot answer "is it laid out", Chromium can.
 */
const assert = require("node:assert/strict");
const path = require("node:path");
const { chromium } = require(process.argv[2] ? path.resolve(process.argv[2]) : "playwright");

(async () => {
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1200, height: 800 } });
  await page.goto("file://" + path.resolve(__dirname, "dialog.html"));
  await page.waitForFunction(() => window.Alpine !== undefined);
  await page.waitForTimeout(150);

  const state = () =>
    page.evaluate(() => {
      const dialog = document.querySelector("dialog.ui-dialog");
      return {
        open: dialog.open,
        modal: dialog.matches(":modal"),
        display: getComputedStyle(dialog).display,
        visible: dialog.getBoundingClientRect().height > 0,
      };
    });

  const closed = await state();
  assert.equal(closed.open, false, "the dialog starts closed");
  assert.equal(closed.display, "none", "a closed dialog must not be laid out: " + JSON.stringify(closed));
  assert.equal(closed.visible, false, "a closed dialog must not take space");

  await page.click("#trigger");
  await page.waitForTimeout(100);
  const opened = await state();
  assert.equal(opened.open, true, "the trigger opens the dialog");
  assert.equal(opened.modal, true, "it opens as a modal");
  assert.equal(opened.display, "grid", "an open dialog is laid out");
  assert.equal(
    await page.evaluate(() => document.activeElement && document.activeElement.id),
    "cancel",
    "focus lands on 取消, not on the destructive button"
  );

  // R125: the panel must be centred in the viewport. The UA sheet sizes a
  // dialog `fit-content`, so `inset: 0` alone leaves it shrink-wrapped in the
  // top-left corner -- the operator saw exactly that.
  const geometry = await page.evaluate(() => {
    const dialog = document.querySelector("dialog.ui-dialog");
    const panel = dialog.querySelector(".ui-dialog-panel");
    const d = dialog.getBoundingClientRect();
    const p = panel.getBoundingClientRect();
    return {
      dialogSize: { w: d.width, h: d.height },
      offset: {
        dx: p.x + p.width / 2 - innerWidth / 2,
        dy: p.y + p.height / 2 - innerHeight / 2,
      },
      viewport: { w: innerWidth, h: innerHeight },
    };
  });
  assert.equal(Math.round(geometry.dialogSize.w), geometry.viewport.w, "the dialog fills the viewport width");
  assert.equal(Math.round(geometry.dialogSize.h), geometry.viewport.h, "the dialog fills the viewport height");
  assert.ok(Math.abs(geometry.offset.dx) <= 1, "the panel is horizontally centred: " + JSON.stringify(geometry));
  assert.ok(Math.abs(geometry.offset.dy) <= 1, "the panel is vertically centred: " + JSON.stringify(geometry));

  await page.click("#cancel");
  await page.waitForTimeout(50);
  const afterCancel = await state();
  assert.equal(afterCancel.open, false, "取消 closes it");
  assert.equal(afterCancel.display, "none", "and it goes away again");

  await page.click("#trigger");
  await page.waitForTimeout(50);
  await page.keyboard.press("Escape");
  await page.waitForTimeout(50);
  assert.equal((await state()).open, false, "Escape closes it");
  assert.equal(
    await page.evaluate(() => document.activeElement && document.activeElement.id),
    "trigger",
    "focus returns to the trigger"
  );

  await browser.close();
  console.log("dialog browser scenarios passed (closed on load, modal open, cancel, Escape, focus return)");
})().catch(error => {
  console.error(error);
  process.exit(1);
});
