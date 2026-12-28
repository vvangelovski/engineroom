// Two windows with the same job, in a real browser. It needs Playwright for Node, and a server
// with a new demo: docs/milestone-2.md has the commands.
//
//     node rooms/tests/walkthrough.cjs http://localhost:8000 FOLDER_FOR_PICTURES
const assert = require("node:assert/strict");
const { chromium } = require("playwright");

const [site, folder] = process.argv.slice(2);

async function signIn(browser, name) {
  const context = await browser.newContext({
    viewport: { width: 900, height: 760 },
    deviceScaleFactor: 2,
  });
  const page = await context.newPage();
  page.errors = [];
  page.on("pageerror", (error) => page.errors.push(String(error)));
  await page.goto(`${site}/login/`);
  await page.fill("[name=username]", name);
  await page.fill("[name=password]", "demo");
  await page.click("button:has-text('Sign in')");
  await page.waitForSelector(`text=Signed in as ${name}`);
  return page;
}

const picture = (page, name) => page.screenshot({ path: `${folder}/${name}.png` });

(async () => {
  const browser = await chromium.launch();
  const office = await signIn(browser, "supervisor");
  const website = await signIn(browser, "contractor");

  // The same job in both windows.
  await office.goto(`${site}/data/workorders/workorder/`);
  await picture(office, "1-backroom-list");
  await office.locator("tr", { hasText: "Lift" }).getByRole("button", { name: "Inspect" }).click();
  await office.waitForSelector("h1:has-text('Inspect: Lift')");
  await picture(office, "2-backroom-form");
  await website.goto(`${site}/jobs/`);
  await website.getByRole("link", { name: "Inspect", exact: true }).click();
  await website.waitForSelector("h3:has-text('Inspect: Lift')");

  // A mistake first, which saves nothing.
  await website.selectOption("[name=answer-result]", "repair");
  await website.click("button:has-text('Send')");
  await website.waitForSelector("text=Describe the repair.");
  await picture(website, "3-website-mistake");
  await website.fill("[name=answer-notes]", "Replace the belt");

  // Both send. The office is first.
  await office.click("button:has-text('Save')");
  await office.waitForSelector("text=Inspection recorded.");
  await picture(office, "4-backroom-saved");
  await website.click("button:has-text('Send')");
  await website.waitForSelector("text=This job has changed since you opened it.");
  assert.equal(await website.inputValue("[name=answer-notes]"), "Replace the belt");
  assert.equal(await website.locator("button:has-text('Send')").count(), 0);
  await picture(website, "5-website-refused");

  assert.deepEqual([...office.errors, ...website.errors], []);
  await browser.close();
  console.log("Both saw what happened.");
})().catch((error) => {
  console.error(error);
  process.exit(1);
});
