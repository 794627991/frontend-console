// 会话流的测试里推帧用的件（conv-model / flow-rail 用）：造行剧本、照数据层的契约往假的仓库里推帧
// （整行到达换新对象、逐字追加就地改文本）。只依赖 Node 内置模块，不写盘。

/** 行剧本的件：每条用例各造各的，行号从 1 起、序号跟着行号（at 是毫秒时间戳）。 */
export const rowMaker = () => {
  let n = 0;
  return (turnId, kind, at, f) => Object.assign({ rowId: ++n, turnId, kind, at, atSeq: n }, f);
};

/** 一整行到了（接在投影的末尾）。 */
export function appendRow(run, row) {
  run.store.snap.rows = run.store.snap.rows.concat([row]);
  run.store.push({ kind: 'deltas', deltas: [{ op: 'row.appended', row }] });
  return row;
}

/** 逐字追加：行对象不换，文本就地长。 */
export function delta(run, row, text) {
  row.text += text;
  run.store.push({ kind: 'deltas', deltas: [{ op: 'row.delta', rowId: row.rowId, path: 'text', append: text }] });
}

/** 会话状态变了。 */
export function stateFrame(run, patch) {
  Object.assign(run.store.snap.state, patch);
  run.store.push({ kind: 'deltas', deltas: [{ op: 'state.updated', patch }] });
}
