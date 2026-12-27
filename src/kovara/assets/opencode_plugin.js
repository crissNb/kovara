// Adds the Kovara brief to OpenCode's system prompt.
// Written by `kovara-cli setup --with-hooks`; running it again overwrites this file.
import { execFile } from "node:child_process"

const COMMAND = "__KOVARA_CLI__"

function loadBrief(directory) {
  return new Promise((resolve) => {
    execFile(COMMAND, ["prime", "--cwd", directory], { timeout: 10_000 }, (error, stdout) => {
      resolve(error ? "" : stdout.trim())
    })
  })
}

export default {
  id: "kovara",
  async setup(ctx) {
    const briefs = new Map()
    await ctx.session.hook("context", async (event) => {
      // One brief per session: a stable system prompt keeps the provider's prompt cache valid
      if (!briefs.has(event.sessionID)) {
        briefs.set(event.sessionID, loadBrief(ctx.location.directory))
      }
      const text = await briefs.get(event.sessionID)
      if (text) event.system.push({ type: "text", text })
    })
  },
}
