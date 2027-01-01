// Runs brief_gate.py before OpenCode starts a subagent. Exit 2 refuses the
// call with the script's message. Anything else lets it through.
import { spawnSync } from "node:child_process"
import { join } from "node:path"

export const ProcessPackBriefGate = async ({ worktree, directory }) => ({
  "tool.execute.before": async (input, output) => {
    if (!/^task$|(delegate_task|spawn_agent)$/.test(input.tool)) return
    const payload = JSON.stringify({ tool_name: input.tool, tool_input: output.args, cwd: directory })
    const script = join(worktree || directory, ".process", "hooks", "brief_gate.py")
    const result = spawnSync("python3", [script], { input: payload, encoding: "utf8", timeout: 10000 })
    // python3 exits 2 by itself when the script is missing, without the gate's message.
    if (result.status === 2 && result.stderr.startsWith("[brief-gate]")) throw new Error(result.stderr.trim())
  },
})
