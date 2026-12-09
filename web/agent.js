// The local AI. Two engines, both on this machine: Chrome's built-in model (Gemma 4 in current Chrome), or a
// model in LM Studio, reached through the page server's /llm/ route.
// Either way the model answers by calling tools that run against the Relate graph in this tab.

const LLM = typeof document === 'undefined' ? '' : new URL('llm/v1/', document.baseURI).href;
const MAX_STEPS = 10;

export async function listModels() {
  const res = await fetch(`${LLM}models`);
  if (!res.ok) throw new Error((await res.text()).slice(0, 200) || `HTTP ${res.status}`);
  const data = await res.json();
  return (data.data || []).map((m) => m.id).filter((id) => !/embed/i.test(id));
}

const SYSTEM = `You answer questions about an analyst's spreadsheets, which are loaded into a graph database (Relate,
openCypher). Use the tools: call get_schema first if you are unsure of names. Cell keys look like
"<file id>::<sheet>!<cell>", for example "sun-devil::Downstream of Station #2!L46". (:Cell)-[:FEEDS]->(:Cell) means
the first cell is read by the formula in the second; a cell nothing reads is a total. (:Cell)-[:IS]->(:Item) links a
cell to its labelled line item, so files meet where they share an Item. (:Decision)-[:ABOUT]->(:Cell) is a number a
person locked, with d.note saying why. Cells have row_label, col_label, num, formula, file, book, addr.
Answer only from what the tools return; never invent numbers. When cells matter, call show_on_map with their keys so
the person sees them. Keep the answer short and plain, and name cells by file and address.`;

// tools: { name: { description, parameters, run: async (args) => result, label: (args) => string } }
export async function ask({ question, model, tools, history = [], onStep = () => {} }) {
  const messages = [{ role: 'system', content: SYSTEM }, ...history, { role: 'user', content: question }];
  const spec = Object.entries(tools).map(([name, t]) => ({ type: 'function', function: { name, description: t.description, parameters: t.parameters } }));
  for (let step = 0; step < MAX_STEPS; step++) {
    const res = await fetch(`${LLM}chat/completions`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ model, messages, tools: spec, temperature: 0.3 }),
    });
    if (!res.ok) throw new Error((await res.text()).slice(0, 300) || `HTTP ${res.status}`);
    const msg = (await res.json()).choices?.[0]?.message || {};
    const calls = msg.tool_calls || [];
    messages.push({ role: 'assistant', content: msg.content || '', ...(calls.length ? { tool_calls: calls } : {}) });
    if (!calls.length) return { answer: clean(msg.content), messages: messages.slice(1) };
    for (const call of calls) {
      const tool = tools[call.function?.name];
      let args = {};
      try { args = JSON.parse(call.function?.arguments || '{}'); } catch { /* keep {} */ }
      let result;
      try {
        result = tool ? await tool.run(args) : { error: `no tool called ${call.function?.name}` };
      } catch (e) {
        result = { error: e.message };
      }
      onStep({ tool: call.function?.name, label: tool?.label?.(args) || call.function?.name, args, result });
      messages.push({ role: 'tool', tool_call_id: call.id, content: JSON.stringify(result).slice(0, 12000) });
    }
  }
  return { answer: 'I stopped after ten steps without a final answer. Try a narrower question.', messages: messages.slice(1) };
}

const clean = (text) => (text || '').replace(/<think>[\s\S]*?<\/think>/g, '').trim();

// ---- Chrome's built-in model (Gemma 4 in current Chrome; Gemini Nano 3 before it) ---------------------
// The Prompt API (`LanguageModel`) runs the model Chrome keeps on the device. chrome://on-device-internals
// shows which one (Broker State: gemma4_component Ready means Gemma 4).
const EN = [{ type: 'text', languages: ['en'] }];
const LM = () => (typeof globalThis !== 'undefined' ? globalThis.LanguageModel : undefined);

export async function chromeModelState() {
  if (!LM()) return 'missing';
  try { return await LM().availability({ expectedInputs: EN, expectedOutputs: EN }); } catch { return 'unavailable'; }
}

async function chromeSession(system, onProgress) {
  return LM().create({
    initialPrompts: [{ role: 'system', content: system }],
    expectedInputs: EN, expectedOutputs: EN,
    monitor(m) { m.addEventListener('downloadprogress', (e) => onProgress(e.loaded)); },
  });
}

// The small model's protocol: one JSON object per reply, a tool call or the answer.
export function parseReply(text) {
  const t = clean(text).replace(/```(?:json)?/g, '');
  for (let start = t.indexOf('{'); start !== -1; start = t.indexOf('{', start + 1)) {
    let depth = 0, inString = false, quote = '';
    for (let i = start; i < t.length; i++) {
      const ch = t[i];
      if (inString) { if (ch === '\\') i++; else if (ch === quote) inString = false; continue; }
      if (ch === '"') { inString = true; quote = ch; } else if (ch === '{') depth++; else if (ch === '}' && --depth === 0) {
        try {
          const obj = JSON.parse(t.slice(start, i + 1));
          if (obj && (typeof obj.tool === 'string' || typeof obj.answer === 'string')) return obj.tool && obj.tool !== 'answer' ? { tool: obj.tool, args: obj.args || {} } : { answer: obj.answer ?? '' };
        } catch { /* not this one */ }
        break;
      }
    }
  }
  return { answer: t.trim() };
}

export async function askChrome({ question, tools, onStep = () => {}, onProgress = () => {} }) {
  const names = Object.keys(tools);
  const toolList = Object.entries(tools).map(([name, t]) => `- ${name}(${Object.keys(t.parameters.properties || {}).join(', ')}): ${t.description}`).join('\n');
  const system = `${SYSTEM}\n\nTools:\n${toolList}\n\nReply with exactly one JSON object: {"tool": "<name>", "args": {...}} to call a tool, or {"tool": "answer", "answer": "<your answer>"} when you are done.`;
  const schema = { type: 'object', properties: { tool: { type: 'string', enum: [...names, 'answer'] }, args: { type: 'object' }, answer: { type: 'string' } }, required: ['tool'] };
  const session = await chromeSession(system, onProgress);
  const say = async (text) => {
    try { return await session.prompt(text, { responseConstraint: schema }); } catch { return session.prompt(text); }
  };
  try {
    let reply = await say(`Question: ${question}`);
    for (let step = 0; step < 6; step++) {
      const parsed = parseReply(reply);
      if (!parsed.tool) return { answer: parsed.answer };
      const tool = tools[parsed.tool];
      let result;
      try { result = tool ? await tool.run(parsed.args) : { error: `no tool called ${parsed.tool}` }; } catch (e) { result = { error: e.message }; }
      onStep({ tool: parsed.tool, label: tool?.label?.(parsed.args) || parsed.tool, args: parsed.args, result });
      reply = await say(`Tool result: ${JSON.stringify(result).slice(0, 3000)}`);
    }
    return { answer: 'I stopped after six steps without a final answer. Try a narrower question, or a larger model in LM Studio.' };
  } finally {
    session.destroy?.();
  }
}
