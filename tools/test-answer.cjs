const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const read = file => fs.readFileSync(__dirname+'/../web/'+file, 'utf8');
const context = vm.createContext({});
context.window = context;
vm.runInContext(read('markdown-it.min.js'), context);
vm.runInContext(read('app.js').split('\n')[0], context);
vm.runInContext(read('assistant-ui.js'), context);
const sources = [{source:4, name:'申请材料.pdf'}, {source:7,name:'附件 "A"'}];
const markdown = [
  '按授权公告日统计，确认 **1 项**。', '',
  '| 字段 | 建议值 | 来源 | 待核实事项 |',
  '|---|---|:---:|---|',
  '| 专利名称 | 出行预测方法、装置、设备和存储介质 | [4] | 无 |',
  '| 授权公告日 | 2022-10-04 | [4][7] | 无 |', '',
  '### 待核实', '',
  '| 专利线索 | 结论 | 来源 | 待核实事项 |',
  '|---|---|---|---|',
  '| 示例 A | 缺少授权日期 | [7] | 补充原件<br>核对日期 |', '',
  '1. 查看证书首页', '2. 确认申请日', '', '> 仅以原件为准。'
].join('\n');
const render = text => context.renderAnswerCitations(text, sources);
const output = render(markdown);
assert.equal(output.match(/<table>/g).length,2);
assert.equal(output.match(/<td /g).length,12);
assert.equal(output.match(/data-ask-citation=/g).length,4);
assert.match(output, /<strong>1 项<\/strong>/);
assert.match(output, /<ol>/);
assert.match(output, /<blockquote>/);
assert.match(output, /<h3>待核实<\/h3>/);
assert.match(output, /<th class="align-center" scope="col">来源/);
assert.match(output, /补充原件<br>核对日期/);
assert.match(render('[99]'), /\[99\]/);
assert.doesNotMatch(render('[99] \u0060[4]\u0060\n\n~~~\n[7]\n~~~'), /<button/);
assert.doesNotMatch(render('<button data-open="x">打开</button> <script>x</script> ![图](https://example.org) [link](javascript:alert(1))'), /<(?:script|img|button|a)\b/);
assert.match(render('| A | B |\n|---|---|\n|a\\|b|c|'), /a\|b/);
console.log('PASS Markdown tables, citations, formatting, escaping and code blocks');
