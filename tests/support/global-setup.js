const { startServer, stopServer } = require("./server");

module.exports = async function globalSetup() {
  const server = await startServer();
  return async () => stopServer(server);
};
