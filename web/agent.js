// The local AI. Two engines, both on this machine: Chrome's built-in model (Gemma 4 in current Chrome), or a
// model in LM Studio, reached through the page server's /llm/ route.
// Either way the model answers by calling tools that run against the Relate graph in this tab.

const LLM = typeof document === 'undefined' ? '' : new URL('llm/v1/', document.baseURI).href;
const MAX_STEPS = 8;

export async function listModels() {
  const res = await fetch(`${LLM}models`);
  if (!res.ok) throw new Error((await res.text()).slice(0, 200) || `HTTP ${res.status}`);
  const data = await res.json();
  return (data.data || []).map((m) => m.id).filter((id) => !/embed/i.test(id));
}

const SYSTEM = `You answer an analyst's questions about their spreadsheets. They are loaded into a graph
database (Relate, openCypher). Prefer the specific tools (shared_line_items, compare_files, what_feeds, what_it_moves,
biggest_totals, search_line_items); write read_cypher only when none of them fits.

The graph, with relationship directions exactly as stored:
  (:Workbook {id, title})-[:HAS]->(:Sheet {name, book})-[:HAS]->(:Cell)
  (:Cell)-[:FEEDS]->(:Cell)   the first cell is read by the formula in the second; a cell nothing reads is a total
  (:Cell)-[:IS]->(:Item {name})   the cell's labelled line item; files meet where they share an Item
  (:Decision {note, at})-[:ABOUT]->(:Cell)   a number a person locked, and why
Cell properties: key, book (file id), file (file title), sheet_name, addr, row_label, col_label, num, text, formula.
Cell keys look like "<file id>::<sheet>!<cell>", e.g. "sun-devil::Downstream of Station #2!L46".

Answer only from what the tools return; never invent numbers. Call show_on_map with the cells your answer is about.
Answer in a few short sentences or a short list. Name cells as "<file> <address>", e.g. "Sun Devil L46".`;

// tools: { name: { description, parameters, run: async (args) => result, label: (args) => string } }
export async function ask({ question, model, tools, history = [], context = '', onStep = () => {} }) {
  const messages = [{ role: 'system', content: `${SYSTEM}${context}` }, ...history, { role: 'user', content: question }];
  let used = 0;
  const spec = Object.entries(tools).map(([name, t]) => ({ type: 'function', function: { name, description: t.description, parameters: t.parameters } }));
  for (let step = 0; step < MAX_STEPS; step++) {
    const last = step === MAX_STEPS - 1;
    if (last) messages.push({ role: 'user', content: 'Stop calling tools. Answer now from the results above, and say plainly what you could not find.' });
    const res = await fetch(`${LLM}chat/completions`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ model, messages, ...(last ? {} : { tools: spec }), temperature: 0.3 }),
    });
    if (!res.ok) throw new Error((await res.text()).slice(0, 300) || `HTTP ${res.status}`);
    const msg = (await res.json()).choices?.[0]?.message || {};
    const calls = msg.tool_calls || [];
    messages.push({ role: 'assistant', content: msg.content || '', ...(calls.length ? { tool_calls: calls } : {}) });
    if (!calls.length && !used && step < 2 && !last) {  // it answered without looking: send it back once
      messages.push({ role: 'user', content: NUDGE });
      continue;
    }
    if (!calls.length) return clean(msg.content) ? { answer: clean(msg.content), messages: messages.slice(1) } : { answer: '', stopped: true, messages: messages.slice(1) };
    used += calls.length;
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
      try { onStep({ tool: call.function?.name, label: tool?.label?.(args) || call.function?.name, args, result }); } catch (e) { console.warn('[cellwise ai] step display', e); }
      messages.push({ role: 'tool', tool_call_id: call.id, content: JSON.stringify(result).slice(0, 12000) });
    }
  }
  return { answer: '', stopped: true, messages: messages.slice(1) };
}

const NUDGE = 'You have not looked at the graph yet. Call a tool first; the files are listed above.';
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

// One Chrome session per conversation, so follow-up questions keep the earlier turns.
export async function askChrome({ question, tools, context = '', session: existing = null, onStep = () => {}, onProgress = () => {} }) {
  const names = Object.keys(tools);
  const toolList = Object.entries(tools).map(([name, t]) => `- ${name}(${Object.keys(t.parameters.properties || {}).join(', ')}): ${t.description}`).join('\n');
  const system = `${SYSTEM}${context}\n\nTools:\n${toolList}\n\nReply with exactly one JSON object: {"tool": "<name>", "args": {...}} to call a tool, or {"tool": "answer", "answer": "<your answer>"} when you are done.`;
  const schema = { type: 'object', properties: { tool: { type: 'string', enum: [...names, 'answer'] }, args: { type: 'object' }, answer: { type: 'string' } }, required: ['tool'] };
  const session = existing || await chromeSession(system, onProgress);
  const say = async (text) => {
    try { return await session.prompt(text, { responseConstraint: schema }); } catch { return session.prompt(text); }
  };
  try {
    let reply = await say(`Question: ${question}`);
    let used = 0;
    for (let step = 0; step < 7; step++) {
      const parsed = parseReply(reply);
      if (!parsed.tool && !used && step < 2) { reply = await say(NUDGE); continue; }
      if (!parsed.tool) return parsed.answer?.trim() ? { answer: parsed.answer, session } : { answer: '', stopped: true, session };
      used += 1;
      const tool = tools[parsed.tool];
      let result;
      try { result = tool ? await tool.run(parsed.args) : { error: `no tool called ${parsed.tool}` }; } catch (e) { result = { error: e.message }; }
      try { onStep({ tool: parsed.tool, label: tool?.label?.(parsed.args) || parsed.tool, args: parsed.args, result }); } catch (e) { console.warn('[cellwise ai] step display', e); }
      reply = await say(`Tool result: ${JSON.stringify(result).slice(0, 3000)}`);
    }
    // out of steps: one last turn, answer only, from what it found
    const finalSchema = { type: 'object', properties: { tool: { type: 'string', enum: ['answer'] }, answer: { type: 'string' } }, required: ['tool', 'answer'] };
    let last = '';
    try { last = await session.prompt('Stop calling tools. Answer now from the tool results above, and say plainly what you could not find.', { responseConstraint: finalSchema }); } catch { /* fall through */ }
    const final = parseReply(last);
    if (!final.tool && final.answer && final.answer.length > 20) return { answer: final.answer, session };
    return { answer: '', stopped: true, session };
  } catch (e) {
    session.destroy?.();
    throw e;
  }
}

// ---- the answer, restructured: a headline, tagged findings, a conclusion --------------------------------
export const ANSWER_SCHEMA = {
  type: 'object',
  properties: {
    headline: { type: 'string' },
    findings: { type: 'array', items: { type: 'object', properties: {
      kind: { type: 'string', enum: ['changed', 'moved', 'agrees', 'differs', 'risk', 'note'] },
      title: { type: 'string' }, detail: { type: 'string' }, cells: { type: 'array', items: { type: 'string' } } }, required: ['kind', 'title'] } },
    conclusion: { type: 'string' },
    caveats: { type: 'array', items: { type: 'string' } },
    next_questions: { type: 'array', items: { type: 'string' } },
  },
  required: ['headline', 'findings', 'conclusion'],
};
const FORMAT = (question, answer) => `Restructure this answer for an analyst, as JSON. Keep every fact and number exactly as written; add nothing.
headline: the direct answer in one sentence. findings: up to 6 points, each with kind (changed, moved, agrees, differs, risk or note),
a short title, a one-sentence detail, and cells: only the cells this answer itself names for that point, copied exactly; use [] when it names none.
conclusion: what it means, in one or two sentences. caveats: anything uncertain. next_questions: two short follow-up questions.

Question: ${question}

Answer: ${answer}`;

export function parseStructured(text) {
  try {
    const t = clean(text).replace(/```(?:json)?/g, '').trim();
    const obj = JSON.parse(t.slice(t.indexOf('{'), t.lastIndexOf('}') + 1));
    return obj && typeof obj.headline === 'string' && Array.isArray(obj.findings) ? obj : null;
  } catch { return null; }
}

export async function structureLM({ model, question, answer }) {
  const res = await fetch(`${LLM}chat/completions`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ model, temperature: 0.1, messages: [{ role: 'user', content: FORMAT(question, answer) }],
      response_format: { type: 'json_schema', json_schema: { name: 'answer', strict: true, schema: ANSWER_SCHEMA } } }),
  });
  if (!res.ok) return null;
  return parseStructured((await res.json()).choices?.[0]?.message?.content || '');
}

export async function structureChrome({ question, answer }) {
  const s = await LM().create({ expectedInputs: EN, expectedOutputs: EN });
  try { return parseStructured(await s.prompt(FORMAT(question, answer), { responseConstraint: ANSWER_SCHEMA })); } catch { return null; } finally { s.destroy?.(); }
}
