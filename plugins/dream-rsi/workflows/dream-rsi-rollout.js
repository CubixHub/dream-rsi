export const meta = {
  name: 'dream-rsi-round',
  description: 'Fan out one Dream-RSI online round: one discovery agent per cell, in parallel',
  whenToUse: 'Pass the JSON returned by `dreamrsi step` (action=spawn_discovery) as args; the orchestrator then runs `dreamrsi step` again.',
  phases: [{ title: 'Discover', detail: 'one dream-rsi:discovery-agent per pending cell' }],
}

// args = the `spawn_discovery` action object from `dreamrsi step`.
const action = args || {}
if (action.action !== 'spawn_discovery' || !Array.isArray(action.cells) || action.cells.length === 0) {
  log('nothing to do: pass the spawn_discovery action from `dreamrsi step` as args')
  return { done: [], skipped: true }
}

phase('Discover')
log(`iteration ${action.iteration} round ${action.round}: ${action.cells.length} cell(s)`)
const results = await parallel(action.cells.map(c => () =>
  agent(
    `You are a Dream-RSI discovery agent. Read the file ${c.prompt_file} and follow it exactly: it names your ` +
    `attempt workspace ${c.node_dir}, the problem file, the artifact to write and the history to read. ` +
    `Finish by creating ${c.node_dir}/AGENT_DONE. Return one line: the cell id and the mechanism you tried.`,
    { label: `cell ${c.cell}`, phase: 'Discover', agentType: 'dream-rsi:discovery-agent',
      model: action.model || undefined },
  ).then(text => ({ cell: c.cell, summary: String(text || '').slice(0, 300) }))
))
const done = results.filter(Boolean)
log(`${done.length}/${action.cells.length} agents returned; now run \`dreamrsi step\``)
return { done, next: 'dreamrsi step' }
