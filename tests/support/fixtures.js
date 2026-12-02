const base = require("@playwright/test");

// The page loads a web font from Google. Block it so runs need no network and
// look the same everywhere (the page falls back to a system font).
exports.test = base.test.extend({
  context: async ({ context }, use) => {
    await context.route(/fonts\.(googleapis|gstatic)\.com/, (route) => route.abort());
    await use(context);
  },
});
exports.expect = base.expect;
