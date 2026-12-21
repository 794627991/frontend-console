// 详情页：头部（色块、名字、角标、描述、来源或本地目录、装量、周安装趋势）、操作钮（中英切换、
// 卸载 / 重装）、术语对照校阅块、markdown 正文。正文经 on.md（skills.js 的 _skRenderMd，markdown-it
// 出口）拿到 HTML 串，这里只负责上屏（dangerouslySetInnerHTML，skills.sh 内容是第三方可发布内容）。
import { ICO16 } from '../../core/icons.js';
import { useMemo } from 'react';
import { useUi } from '../useui.js';
import { detailView, detailBody } from './model.js';
import { SkIco } from './ico.js';


export function SkDetail({ store, on }) {
  const det = useUi(store, 'det');
  const detWait = useUi(store, 'detWait');
  const detErr = useUi(store, 'detErr');
  const detZh = useUi(store, 'detZh');
  const zhBusy = useUi(store, 'zhBusy');
  const instKeys = useUi(store, 'instKeys');
  const inst = useUi(store, 'inst');
  const body = det ? detailBody(det, detZh) : '';
  const html = useMemo(() => (body ? on.md(body) : ''), [body, on]);
  if (detErr) return <div className="sk-empty">{detErr}</div>;
  if (!det) return <div className="sk-empty">{detWait || ''}</div>;
  const v = detailView(det, detZh, zhBusy, instKeys, (inst || []).some((s) => s.name === det.name));
  const gloss = v.glossRows.length ? (
    <div className="sk-gloss"><b>术语对照</b>
      {v.glossRows.map((g, i) => <span key={i}>{g.k} → {g.v}</span>)}
    </div>
  ) : null;
  return (
    <>
      <div className="sk-sec sk-det-h">
        <SkIco v={v.ico}></SkIco>
        <div className="sk-card-m">
          <div className="sk-card-n"><b>{v.name}</b>
            {v.off ? <u className="sk-offtag">已禁用</u> : null}</div>
          <div className="sk-card-d">{v.desc}</div>
          <div className="sk-card-f"><span>{v.foot}</span>
            {v.installs !== null
              ? <span><span style={{ verticalAlign: '-2.5px' }}
                  dangerouslySetInnerHTML={{ __html: ICO16.download }}></span> {v.installs}</span>
              : null}
          </div>
        </div>
        {v.trend ? (
          <div className="sk-trend"><b>周安装趋势</b>
            <span className="sk-trend-bars">
              {v.trend.bars.map((b, i) => <i key={i} style={{ height: b.h + 'px' }} title={b.title}></i>)}
            </span>
            <span className="sk-trend-num">{v.trend.num}</span>
          </div>
        ) : null}
        <span className="sk-ops">
          {v.ops.map((o, i) => (
            <button type="button" key={i}
              className={'sk-btn sm' + (o.pri ? ' pri' : '') + (o.danger ? ' danger' : '')}
              {...(o.attrs || {})} disabled={o.busy || undefined}
              onClick={() => (o.act === 'zh' ? on.detailZh()
                : o.act === 'uninstall' ? on.uninstall(o.name) : on.doInstall())}>
              {o.label}</button>
          ))}
        </span>
      </div>
      {v.review ? <div className="sk-review"><b>{v.reviewTitle}</b>{gloss}</div> : null}
      <div className="sk-md" dangerouslySetInnerHTML={{ __html: html }}></div>
    </>
  );
}
