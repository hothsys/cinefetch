const base = require("@playwright/test");
const { routeFonts } = require("./fonts");

// The page loads a web font from Google. Serve it from disk so runs need no
// network and render the real font everywhere.
exports.test = base.test.extend({
  context: async ({ context }, use) => {
    await routeFonts(context);
    await use(context);
  },
});
exports.expect = base.expect;
