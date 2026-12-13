// harness duration.js：时长的两种写法——秒表用的紧凑写法与给人读的写法。纯函数。
  // 秒表、计时行用的紧凑写法：不到一分钟写「12s」，不到一小时写「3m5s」，再长写「1h2m3s」
  function _hgFmtDur(sec) {
    sec = Math.max(0, Math.round(sec));
    if (sec < 60) return sec + 's';
    if (sec < 3600) return Math.floor(sec / 60) + 'm' + (sec % 60 ? sec % 60 + 's' : '');
    return Math.floor(sec / 3600) + 'h' + Math.floor((sec % 3600) / 60) + 'm' + (sec % 60 ? sec % 60 + 's' : '');
  }
  // 给人读的写法：不到一分钟写「45 秒」，不到一小时写「3 分 5 秒」，再长写「1 时 2 分」
  function _hgTurnDurTxt(ms) {
    let s = Math.max(0, Math.round(ms / 1000));
    if (s < 60) return s + ' 秒';
    const m = Math.floor(s / 60); s %= 60;
    if (m < 60) return m + ' 分' + (s ? ' ' + s + ' 秒' : '');
    const h = Math.floor(m / 60);
    return h + ' 时 ' + (m % 60) + ' 分';
  }

export { _hgFmtDur, _hgTurnDurTxt };
