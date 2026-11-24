import React, { useEffect, useRef, useState } from 'react';
import { api, apiFetch, dateText } from './api';
import { Button, Modal, labels } from './prototype/ui';
import './artist-handoff.css';

type Artist = { id: string; name: string; active: boolean; eligible?: boolean };
type Action = 'pool' | 'transfer' | 'follow' | 'hold';
type Category = Exclude<Action, 'hold'> | 'check' | 'history' | 'following';
type Task = {
  id: string;
  name: string;
  code: string;
  site: string;
  batch: number;
  state: string;
  due_date: string | null;
  disposition: Category;
  snapshot: string;
  owner_name: string | null;
  following: string | null;
  deliveries: number;
  upload_count: number;
  legacy_files: boolean;
  markets: { site: string; state: string; draft_count: number; has_note: boolean }[];
};
type Choice = { action: Action; successor: string };
type Receipt = {
  id: string;
  source_name: string;
  lead_name: string;
  reason: string;
  created_at: string;
  historical_count: number;
  deferred_tasks: string[];
  changed_tasks: string[];
  changed_items: { id: string; code: string }[];
  tasks: {
    id: string;
    code: string;
    name: string;
    site: string;
    action: Action;
    state: string;
    current_artist: string | null;
    owner_name: string | null;
    successor_name: string | null;
    sync_state: string;
    feishu_state: string | null;
  }[];
};
const actions: Record<Action, string> = {
  pool: '退回公共池',
  transfer: '原任务转交',
  follow: '跟进验收',
  hold: '暂缓，待核实',
};
const sections: [Category, string][] = [
  ['pool', '待核实后退池'],
  ['transfer', '需要接手美工'],
  ['follow', '待验收'],
  ['check', '需要核实'],
  ['following', '已安排验收跟进'],
  ['history', '已验收历史'],
];
const syncLabels: Record<string, string> = {
  none: '沿用当前验收流程',
  queued: '等待飞书同步',
  running: '飞书同步中',
  succeeded: '飞书已回读',
  failed: '飞书同步失败',
  retrying: '等待飞书重新同步',
  unlinked: '未关联飞书记录',
  disabled: '飞书同步未启用',
};
const endpoint = '/api/artist-handoffs';
const errorText = (e: unknown) => (e instanceof Error ? e.message : '读取失败，请重试');

export default function HandoffEntry({
  people,
  viewOnly,
  onChanged,
}: {
  people: Artist[];
  viewOnly: boolean;
  onChanged: () => void;
}) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button kind="soft" onClick={() => setOpen(true)}>
        离职交接
      </Button>
      {open && (
        <HandoffDialog
          people={people}
          viewOnly={viewOnly}
          onChanged={onChanged}
          onClose={() => setOpen(false)}
        />
      )}
    </>
  );
}

function HandoffDialog({
  people,
  viewOnly,
  onChanged,
  onClose,
}: {
  people: Artist[];
  viewOnly: boolean;
  onChanged: () => void;
  onClose: () => void;
}) {
  const [artists, setArtists] = useState<Artist[]>([]),
    [recent, setRecent] = useState<{ id: string; name: string; lead_name: string; created_at: string }[]>([]);
  const [receiptOffset, setReceiptOffset] = useState(0),
    [moreReceipts, setMoreReceipts] = useState(false);
  const [source, setSource] = useState(''),
    [tasks, setTasks] = useState<Task[]>([]),
    [choices, setChoices] = useState<Record<string, Choice>>({});
  const [legacy, setLegacy] = useState<{ code: string; name: string; site: string }[]>([]);
  const [checked, setChecked] = useState(false),
    [reason, setReason] = useState('美工离职交接'),
    [busy, setBusy] = useState(false);
  const [directoryLoading, setDirectoryLoading] = useState(true),
    [previewLoading, setPreviewLoading] = useState(false),
    [error, setError] = useState(''),
    [refresh, setRefresh] = useState(0);
  const [batch, setBatch] = useState(''),
    [receipt, setReceipt] = useState<Receipt | null>(null),
    [receiptRefresh, setReceiptRefresh] = useState(0);
  const requestKey = useRef({ body: '', key: '' }),
    sending = useRef(false);
  const receiptSource = viewOnly ? source : '';
  useEffect(() => {
    let current = true;
    setDirectoryLoading(true);
    setError('');
    const params = new URLSearchParams({ receipt_offset: String(receiptOffset) });
    if (receiptSource) params.set('receipt_source', receiptSource);
    setRecent([]);
    setMoreReceipts(false);
    api(endpoint + '?' + params.toString())
      .then((d) => {
        if (current) {
          setArtists(d.artists);
          setRecent(d.recent);
          setMoreReceipts(Boolean(d.more_receipts));
        }
      })
      .catch((e) => {
        if (current) setError(errorText(e));
      })
      .finally(() => {
        if (current) setDirectoryLoading(false);
      });
    return () => {
      current = false;
    };
  }, [refresh, receiptOffset, receiptSource]);
  useEffect(() => {
    let current = true;
    setTasks([]);
    setLegacy([]);
    setChoices({});
    setChecked(false);
    setError('');
    setPreviewLoading(Boolean(source && !batch));
    if (!source || batch) return;
    api(endpoint + '/preview/' + source)
      .then((d) => {
        if (!current) return;
        const rows: Task[] = d.tasks;
        const defaults: Record<string, Choice> = {};
        for (const task of rows) {
          if (!viewOnly && ['pool', 'transfer', 'follow'].includes(task.disposition))
            defaults[task.id] = { action: task.disposition as Action, successor: '' };
        }
        setTasks(rows);
        setLegacy(d.legacy_history);
        setChoices(defaults);
      })
      .catch((e) => {
        if (current) setError(errorText(e));
      })
      .finally(() => {
        if (current) setPreviewLoading(false);
      });
    return () => {
      current = false;
    };
  }, [source, batch, refresh, viewOnly]);
  useEffect(() => {
    if (!batch) return;
    let current = true;
    let timer: ReturnType<typeof setTimeout>;
    async function read() {
      try {
        const d: Receipt = await api(endpoint + '/' + batch);
        if (!current) return;
        setReceipt(d);
        setError('');
        if (d.tasks.some((t) => ['queued', 'running', 'retrying'].includes(t.sync_state)))
          timer = setTimeout(read, 5000);
      } catch (e) {
        if (current) setError(errorText(e));
      }
    }
    void read();
    return () => {
      current = false;
      clearTimeout(timer);
    };
  }, [batch, receiptRefresh]);
  const loading = directoryLoading || previewLoading;
  const choicesForWrite = tasks.filter((t) => choices[t.id] && choices[t.id].action !== 'hold');
  const poolCount = choicesForWrite.filter((t) => choices[t.id].action === 'pool').length;
  const needsArtist = choicesForWrite.some(
    (t) => choices[t.id].action === 'transfer' && !choices[t.id].successor
  );
  const successors = people.filter((p) => p.eligible && p.id !== source);
  function choose(id: string, choice: Choice) {
    setChoices((prev) => ({ ...prev, [id]: choice }));
    setChecked(false);
  }
  async function submit() {
    if (
      viewOnly ||
      sending.current ||
      needsArtist ||
      !reason.trim() ||
      !choicesForWrite.length ||
      (poolCount > 0 && !checked)
    )
      return;
    sending.current = true;
    setBusy(true);
    setError('');
    const body = JSON.stringify({
      source_id: source,
      reason: reason.trim(),
      tasks: choicesForWrite.map((t) => ({
        task_id: t.id,
        snapshot: t.snapshot,
        action: choices[t.id].action,
        successor_id: choices[t.id].action === 'transfer' ? choices[t.id].successor : null,
        checked_no_local_work: choices[t.id].action === 'pool' && checked,
      })),
    });
    if (requestKey.current.body !== body) requestKey.current = { body, key: crypto.randomUUID() };
    try {
      const response = await apiFetch(endpoint, {
        method: 'POST',
        body,
        headers: { 'Content-Type': 'application/json', 'Idempotency-Key': requestKey.current.key },
      });
      const result = await response.json();
      setReceipt(null);
      setBatch(result.id);
      onChanged();
    } catch (e) {
      setError(errorText(e));
    } finally {
      sending.current = false;
      setBusy(false);
    }
  }
  const footer = batch ? (
    <>
      <Button onClick={() => setReceiptRefresh((n) => n + 1)}>刷新回执</Button>
      {viewOnly && (
        <Button
          onClick={() => {
            setReceipt(null);
            setBatch('');
          }}
        >
          返回清单
        </Button>
      )}
      <Button onClick={onClose}>{viewOnly ? '关闭' : '完成'}</Button>
    </>
  ) : viewOnly ? (
    <Button onClick={onClose}>关闭</Button>
  ) : (
    <>
      <Button disabled={busy} onClick={onClose}>
        取消
      </Button>
      <Button
        kind="primary"
        onClick={submit}
        disabled={
          busy ||
          loading ||
          needsArtist ||
          !reason.trim() ||
          !choicesForWrite.length ||
          choicesForWrite.length > 1000 ||
          (poolCount > 0 && !checked)
        }
      >
        {busy ? '正在交接…' : '确认交接 ' + choicesForWrite.length + ' 套'}
      </Button>
    </>
  );
  return (
    <Modal
      wide
      title={batch ? '离职交接回执' : viewOnly ? '离职交接（只读）' : '离职交接'}
      className="artist-handoff"
      onClose={() => {
        if (!sending.current) onClose();
      }}
      footer={footer}
    >
      {error && (
        <div role="alert" className="note-box">
          {error}{' '}
          <Button
            kind="text small"
            disabled={busy}
            onClick={() => (batch ? setReceiptRefresh((n) => n + 1) : setRefresh((n) => n + 1))}
          >
            重新读取
          </Button>
        </div>
      )}
      {batch ? (
        receipt ? (
          <ReceiptView receipt={receipt} />
        ) : (
          <p role="status">正在读取交接结果…</p>
        )
      ) : (
        <>
          <label className="field">
            离职人员
            <select
              value={source}
              disabled={busy}
              onChange={(e) => {
                setReceiptOffset(0);
                setSource(e.target.value);
              }}
            >
              <option value="">{viewOnly ? '选择美工查看清单与回执' : '选择有制图任务的美工'}</option>
              {artists.map((a) => (
                <option key={a.id} value={a.id}>
                  {a.name}
                  {!a.active ? '（已停用）' : ''}
                </option>
              ))}
            </select>
          </label>
          {loading && <p role="status">正在读取…</p>}
          {(!source || viewOnly) && (viewOnly || recent.length > 0 || receiptOffset > 0) && (
            <section>
              <h3>{viewOnly ? '交接回执' : '最近办理'}</h3>
              {!directoryLoading && !error && !recent.length && (
                <p>{source ? '该人员暂无交接回执。' : '暂无交接回执。'}</p>
              )}
              {recent.map((r) => (
                <div key={r.id}>
                  <Button kind="text" onClick={() => setBatch(r.id)}>
                    {r.name} · {dateText(r.created_at)}
                    {viewOnly && ' · 办理人 ' + r.lead_name}
                  </Button>
                </div>
              ))}
              {(receiptOffset > 0 || moreReceipts) && (
                <div className="live-actions">
                  <Button
                    disabled={directoryLoading || receiptOffset === 0}
                    onClick={() => setReceiptOffset((n) => n - 20)}
                  >
                    上一页回执
                  </Button>
                  <Button
                    disabled={directoryLoading || !moreReceipts}
                    onClick={() => setReceiptOffset((n) => n + 20)}
                  >
                    下一页回执
                  </Button>
                </div>
              )}
            </section>
          )}
          {!loading && source && !tasks.length && !legacy.length && !error && (
            <p>此人员在你的管理范围内没有制图任务。</p>
          )}
          {legacy.length > 0 && (
            <details>
              <summary>旧流程已验收历史 · {legacy.length} 套</summary>
              {legacy.map((t, i) => (
                <p key={i}>
                  {t.code} · {t.name} · {t.site}
                </p>
              ))}
            </details>
          )}
          {tasks.length > 0 && (
            <fieldset disabled={busy} className="handoff-plan">
              {sections.map(([category, title]) => {
                const rows = tasks.filter((t) => t.disposition === category);
                if (!rows.length) return null;
                return (
                  <details key={category} open={['pool', 'transfer', 'follow', 'check'].includes(category)}>
                    <summary>
                      {title} <strong>{rows.length} 套</strong>
                    </summary>
                    {!viewOnly && category === 'transfer' && rows.length > 1 && (
                      <label className="handoff-bulk">
                        统一接手美工
                        <select
                          value=""
                          onChange={(e) => {
                            const successor = e.target.value;
                            if (successor)
                              setChoices((prev) => ({
                                ...prev,
                                ...Object.fromEntries(
                                  rows.map((t) => [t.id, { action: 'transfer' as const, successor }])
                                ),
                              }));
                          }}
                        >
                          <option value="">为本组任务选择美工</option>
                          {successors.map((a) => (
                            <option key={a.id} value={a.id}>
                              {a.name}
                            </option>
                          ))}
                        </select>
                      </label>
                    )}
                    {rows.map((t) => (
                      <div key={t.id} className="handoff-task">
                        <div>
                          <strong>
                            {t.code} · {t.name}
                          </strong>
                          <small>
                            {t.site} · 第 {t.batch} 批 · {labels[t.state]}
                            {t.due_date && ' · 交期 ' + t.due_date}
                            {t.deliveries > 0 && ' · ' + t.deliveries + ' 版交付'}
                            {t.upload_count > 0 && ' · 已上传 ' + t.upload_count + ' 个文件'}
                            {t.legacy_files && ' · 有旧流程成品附件'}
                          </small>
                          {t.markets.length > 0 && (
                            <small>
                              {t.markets
                                .map(
                                  (m) =>
                                    m.site +
                                    ' ' +
                                    labels[m.state] +
                                    (m.draft_count ? ' · ' + m.draft_count + ' 张草稿' : '') +
                                    (m.has_note ? ' · 有草稿说明' : '')
                                )
                                .join(' / ')}
                            </small>
                          )}
                          {['follow', 'following'].includes(category) && (
                            <small>
                              验收人 · {t.owner_name || '待核实'}
                              {t.following && '　跟进人 · ' + t.following}
                            </small>
                          )}
                          {category === 'check' && <small>请核实商品状态、验收负责人和站点记录。</small>}
                        </div>
                        {!viewOnly && choices[t.id] && (
                          <div className="handoff-options">
                            <select
                              aria-label={t.code + ' 处理方式'}
                              value={choices[t.id].action}
                              onChange={(e) =>
                                choose(t.id, { action: e.target.value as Action, successor: '' })
                              }
                            >
                              {(category === 'pool'
                                ? ['pool', 'transfer', 'hold']
                                : category === 'transfer'
                                  ? ['transfer', 'hold']
                                  : ['follow', 'hold']
                              ).map((a) => (
                                <option value={a} key={a}>
                                  {actions[a as Action]}
                                </option>
                              ))}
                            </select>
                            {choices[t.id].action === 'transfer' && (
                              <select
                                aria-label={t.code + ' 接手美工'}
                                value={choices[t.id].successor}
                                onChange={(e) =>
                                  choose(t.id, { action: 'transfer', successor: e.target.value })
                                }
                              >
                                <option value="">选择接手美工</option>
                                {successors.map((a) => (
                                  <option key={a.id} value={a.id}>
                                    {a.name}
                                  </option>
                                ))}
                              </select>
                            )}
                          </div>
                        )}
                      </div>
                    ))}
                  </details>
                );
              })}
              {!viewOnly && !!poolCount && (
                <label className="handoff-confirm">
                  <input type="checkbox" checked={checked} onChange={(e) => setChecked(e.target.checked)} />
                  已逐套核实拟退池的 {poolCount} 套没有本地源文件或其他未上传成果。
                </label>
              )}
              {!viewOnly && (
                <label className="field">
                  交接原因或资料交接说明
                  <textarea
                    maxLength={500}
                    rows={2}
                    value={reason}
                    onChange={(e) => setReason(e.target.value)}
                  />
                </label>
              )}
              {choicesForWrite.length > 1000 && (
                <p role="alert">每次可交接 1000 套，请将其余任务先设为暂缓。</p>
              )}
            </fieldset>
          )}
        </>
      )}
    </Modal>
  );
}

function ReceiptView({ receipt }: { receipt: Receipt }) {
  const counts = (a: Action) => receipt.tasks.filter((t) => t.action === a).length;
  return (
    <section>
      <h3>{receipt.source_name}</h3>
      <p>
        办理人 · {receipt.lead_name}　交接原因 · {receipt.reason}
      </p>
      <p>
        {dateText(receipt.created_at)} · 退池 {counts('pool')} 套 · 转交 {counts('transfer')} 套 · 跟进验收{' '}
        {counts('follow')} 套 · 已验收历史 {receipt.historical_count} 套
      </p>
      {receipt.deferred_tasks.length > 0 && (
        <p>另有 {receipt.deferred_tasks.length} 套暂缓办理，可重新打开交接预览继续处理。</p>
      )}
      {receipt.changed_tasks.length > 0 && (
        <p role="alert" className="note-box">
          {receipt.changed_tasks.length} 套在预览后发生变化，已跳过。请重新预览核实。{' '}
          {receipt.changed_items.map((i) => i.code).join('、')}
        </p>
      )}
      {receipt.tasks.map((t) => (
        <div className="handoff-task" key={t.id}>
          <div>
            <strong>
              {t.code} · {t.name}
            </strong>
            <small>
              {actions[t.action]}
              {t.successor_name && '给 ' + t.successor_name} · 工作台当前为
              {t.state === 'pool' ? '待分配' : labels[t.state]}
              {t.current_artist && ' · 执行美工 ' + t.current_artist}
              {t.action === 'follow' && ' · 验收人 ' + (t.owner_name || '待核实')}
            </small>
          </div>
          <span>
            {syncLabels[t.sync_state] || '待核实'}
            {t.feishu_state && ' · ' + t.feishu_state}
          </span>
        </div>
      ))}
    </section>
  );
}
