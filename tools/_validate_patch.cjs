const YAML = require('C:/Users/adong/.dsh/profiles/desktop/node_modules/yaml');
const fs = require('fs');
const p = 'C:/Users/adong/.dsh/profiles/desktop/cordis.patch.yml';

const doc = YAML.parse(fs.readFileSync(p, 'utf8'));
console.log('顶层条目数:', doc.length);
const ids = doc.map(e => e && e.id);
console.log('所有 id:', ids.join(', '));

const target = doc.filter(e => e && e.id === 'llm-pi-ai');
const cfg = target[0] && target[0].config;
const r = cfg && cfg.providers && cfg.providers['local-qwen'];
const h = r && r.headers;

console.log('\n路由内容:');
console.log(JSON.stringify(r, null, 2));

const checks = [
  ['原 8 条配置未丢失', doc.length === 9 && ids.includes('agent-default-model') && ids.includes('agent-preset-registry')],
  ['local-qwen 路由存在', !!r],
  ['api = openai-completions', r && r.api === 'openai-completions'],
  ['baseURL 正确', r && r.baseURL === 'http://127.0.0.1:8080/v1'],
  ['models 非空', r && Array.isArray(r.models) && r.models.length > 0],
  ['headers 存在', !!h],
  ['Authorization 头存在', h && typeof h.Authorization === 'string' && h.Authorization.length > 0],
  ['Authorization 值非空', h && h.Authorization.trim().length > 0],
  ['headers 是纯字符串字典', h && Object.values(h).every(v => typeof v === 'string')],
  ['contextWindow 是数字', r && typeof r.models[0].contextWindow === 'number'],
];
console.log('\n结构断言:');
let bad = 0;
for (const [name, ok] of checks) {
  console.log('  ' + (ok ? 'PASS' : 'FAIL') + '  ' + name);
  if (!ok) bad++;
}
console.log(bad === 0 ? '\n全部通过 (' + checks.length + ' 项)' : '\n有 ' + bad + ' 项失败');
process.exitCode = bad === 0 ? 0 : 1;
