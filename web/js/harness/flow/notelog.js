// 主代理发给子代理的消息、子投影里对应的那一行还没到的：记在账上。窗格只认投影，告知的消息得有人垫着——窗格开着
// 就交给它（立刻显示、开新的一轮），窗格重开时把还没销账的再交一遍（视图是重建的，什么都记不得）；子投影里那一行
// 到了才销账。切会话一次清。
//
// 纯数据，不碰界面、不读全局。键是发出时手边有的那一个（派发时是调用号，续派时是代理号），所以「哪些键算这个
// 子代理的」要调用方交进来：代理号、这次开窗格用的键、调用号到代理号的桥。

/** 建一本账。返回 { put, due, taken, clear }。 */
export function createNoteLog() {
  const rows = [];              // { key, text, n }：n 是记下的先后
  let n = 0;
  // 这些键里记着的都属于这个子代理：代理号本身、这次用的键、桥到它的那些调用号
  const mine = (r, aid, tid, bridge) => r.key === aid || (tid && r.key === tid) || (!!bridge && bridge[r.key] === aid);

  return {
    /** 记一条。同一条告知两次只算一次。返回是不是新记上的。 */
    put(key, text) {
      const t = String(text || '').trim();
      if (!key || !t) return false;
      if (rows.some((r) => r.key === key && r.text === t)) return false;
      rows.push({ key, text: t, n: ++n });
      return true;
    },
    /** 属于这个子代理的、还没销账的，按记下的先后。tid 是这次开窗格用的键，bridge 是调用号 → 代理号。 */
    due(aid, tid, bridge) {
      return rows.filter((r) => mine(r, aid, tid, bridge)).sort((a, b) => a.n - b.n).map((r) => r.text);
    },
    /** 子投影里对应的那一行到了：销掉这个子代理名下最早的那一条。返回销掉几条。 */
    taken(aid, text, bridge) {
      const t = String(text || '').trim();
      const i = rows.findIndex((r) => r.text === t && mine(r, aid, '', bridge));
      if (i < 0) return 0;
      rows.splice(i, 1);
      return 1;
    },
    /** 切会话：一次清。 */
    clear() { rows.length = 0; },
  };
}
