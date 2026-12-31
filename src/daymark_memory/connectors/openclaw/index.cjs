"use strict";

const { execFile } = require("node:child_process");
const { readFileSync } = require("node:fs");
const { isAbsolute, join } = require("node:path");

// A single profile belongs to one owner. The one-shot local CLI has no
// memoryAudience. Other surfaces must attest to a private owner audience.
function permitted(ctx) {
  if (ctx.agentId !== "main" || ctx.senderIsOwner !== true || ctx.sandboxed !== false ||
      ctx.backgroundRun || typeof ctx.assertInvocationCurrent !== "function") return false;
  if (ctx.memoryAudience !== undefined) {
    return ctx.memoryAudience?.kind === "owner-private" && ctx.memoryAudience.agentId === "main";
  }
  return ctx.oneShotCliRun === true && !ctx.messageChannel && !ctx.nativeChannelId &&
    !ctx.deliveryContext;
}

function lookup(python, argv, params, signal) {
  return new Promise((resolve, reject) => {
    const input = JSON.stringify(params);
    const child = execFile(python, argv, {
      signal, timeout: 10_000, maxBuffer: 256 * 1024, encoding: "utf8",
    }, (error, stdout) => {
      if (error) return reject(error);
      try {
        resolve(JSON.stringify(JSON.parse(stdout)));
      } catch (err) {
        reject(err);
      }
    });
    // An absent interpreter or an early Python exit can close this pipe.
    child.stdin.on("error", reject);
    child.stdin.end(input);
  });
}

module.exports = {
  id: "daymark-ledger",
  name: "Daymark Memory",
  register(api) {
    const { python, home, tools } = JSON.parse(readFileSync(join(__dirname, "daymark.json"), "utf8"));
    if (!isAbsolute(python) || !isAbsolute(home) || tools.length !== 2 ||
        !["daymark_search", "daymark_read"].every(name => tools.some(t => t.name === name))) {
      throw new Error("Invalid Daymark binding. Reconnect this profile.");
    }
    for (const { name, description, parameters } of tools) {
      // Bind authority when the plugin loads. Only data travels over stdin.
      const argv = ["-I", "-B", "-m", "daymark_memory.daymark", "--home", home, "invoke", name];
      api.registerTool({
        contextVersion: 2,
        create(ctx) {
          if (!permitted(ctx)) return null;
          function guard() {
            ctx.assertInvocationCurrent();
            ctx.assertMemoryAudienceCurrent?.();
          }
          return {
            name, label: name, description, parameters,
            async execute(_id, params, signal) {
              guard();
              let text;
              try {
                text = await lookup(python, argv, params, signal);
              } catch {
                text = JSON.stringify({ error: "Daymark lookup failed. Check the local installation." });
              }
              guard();
              return { content: [{ type: "text", text }], details: {} };
            },
          };
        },
      }, { name });
    }
  },
};
