import Pagination from './Pagination';
import DeliveryDownload from './DeliveryDownload';
import {SecureImage,DownloadLink} from './Media';
import {artworkFacts} from './factsHelpers';
import {pendingEdit,legacyInFlight,legacyArchived} from './workbenchNavigation';
import BriefReview from './BriefReview';
import {textIssues} from './briefPolicy';
import React,{useEffect,useId,useRef,useState} from 'react';
import {Button,Field,Help,Icon,Modal,labels} from './prototype/ui';
import {apiFetch,dateText} from './api';
import {createReviewDraft,REVIEW_SAVE_DELAY,type ReviewSaveState} from './reviewDraft';
import {briefFields,briefImageCount} from './briefHelpers';
import {positionThumbnailPreview} from './thumbnailPreview';

const MAX_MARKET_DELIVERY_IMAGES = 12;

function handoffHistoryLabel(detail:any) {
 const action:Record<string,string>={pool:'退回公共池',transfer:'转给 '+(detail.successor_name||'接手美工'),follow:'跟进验收'};
 return ['美工离职交接',detail.source_name,action[detail.action],detail.reason].filter(Boolean).join(' · ');
}
export function Thumb({id}:any){return id?<SecureImage className="thumb" src={'/api/assets/'+id+'?size=thumbnail'} alt="商品图片"/>:<div className="thumb mini-illustration" aria-label="商品"><Icon name="box"/></div>}
export function PreviewThumb({id,name,variant='button'}:any){
 const anchor=useRef<HTMLElement>(null),bubble=useRef<HTMLDivElement>(null),[shown,setShown]=useState(false);
 function hide(){if(bubble.current?.matches(':popover-open'))bubble.current.hidePopover();setShown(false)}
 function show(){const b=bubble.current,a=anchor.current;if(!b||!a)return;const position=positionThumbnailPreview(a.getBoundingClientRect(),innerWidth,innerHeight);b.style.width=position.width+'px';b.style.left=position.left+'px';b.style.top=position.top+'px';if(!b.matches(':popover-open'))b.showPopover();setShown(true)}
 function toggle(){shown?hide():show()}
 useEffect(()=>{window.addEventListener('scroll',hide,true);window.addEventListener('resize',hide);return()=>{window.removeEventListener('scroll',hide,true);window.removeEventListener('resize',hide)}},[]);
 useEffect(()=>{if(!shown)return;const escape=(e:KeyboardEvent)=>{if(e.key==='Escape')hide()};document.addEventListener('keydown',escape);return()=>document.removeEventListener('keydown',escape)},[shown]);
 if(!id)return <Thumb/>;
 const trigger=variant==='inline'
  ? <span ref={anchor as React.RefObject<HTMLSpanElement>} className="task-thumbnail-trigger inline" aria-hidden="true" onMouseEnter={show} onMouseLeave={hide}><Thumb id={id}/></span>
  : <button ref={anchor as React.RefObject<HTMLButtonElement>} type="button" className="task-thumbnail-trigger" aria-label={'预览商品图片 '+name} aria-expanded={shown} onMouseEnter={show} onMouseLeave={hide} onFocus={show} onBlur={hide} onClick={toggle}><Thumb id={id}/></button>;
 return <>{trigger}<div ref={bubble} popover="manual" className="task-thumbnail-popover" role="tooltip">{shown&&<SecureImage src={'/api/assets/'+id+'?size=preview'} loading="eager" alt={name}/>}<span>{name}</span></div></>;
}
export function QueueList({items,selected,select,query,setQuery,scope,onScopeChange,pendingCount,confirmedCount,totalCount,busy,mode,page,loading,error,onRetry,onPage,timeRange,dateFrom,dateTo,onTime,historySearch}:any){
 const [dateOpen,setDateOpen]=useState(false),[start,setStart]=useState(''),[end,setEnd]=useState(''),[dateError,setDateError]=useState('');
 const today=new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date());
 const ago=(days:number)=>new Date(Date.parse(today+'T12:00:00Z')-days*86400000).toISOString().slice(0,10);
 const rangeText=query.trim()?'未完结 · 不限时间':timeRange==='all'?'所有日期':timeRange==='custom'?dateFrom+'～'+dateTo:ago(Number(timeRange||7)-1)+'～'+today;
 function editDates(){setStart(dateFrom||ago(6));setEnd(dateTo||today);setDateError('');setDateOpen(true)}
 return <aside className="panel sidebar" aria-label="商品任务列表">
  <div className="sidebar-head">
   <div className="sidebar-title"><h2>商品任务</h2><span>{pendingCount} 项待处理</span></div>
   <div className="edit-queue-scope" role="group" aria-label="商品列表范围">
    <button type="button" aria-pressed={scope==='pending'} disabled={busy} onClick={()=>onScopeChange('pending')}>待处理 <span>{pendingCount}</span></button>
    {mode==='facts'&&<button type="button" aria-pressed={scope==='confirmed'} disabled={busy} onClick={()=>onScopeChange('confirmed')}>已确认 <span>{confirmedCount}</span></button>}<button type="button" aria-pressed={scope==='all'} disabled={busy} onClick={()=>onScopeChange('all')}>全部任务 <span>{totalCount}</span></button>
   </div>
   <label className="search"><Icon name="search"/><input aria-label="搜索商品" type="search" placeholder="搜索品名 / SKU / 站点 / 运营" value={query} onChange={e=>setQuery(e.target.value)}/></label>
   {scope==='all'&&<div className="queue-time"><label htmlFor="queue-time-range" title="按首次录入工作台的日期筛选；修改资料或验收不改变日期">时间</label><span title={rangeText} onClick={()=>timeRange==='custom'&&!query.trim()&&editDates()}>{rangeText}</span>{query.trim()?<strong>未完结历史</strong>:<select id="queue-time-range" aria-label="时间范围" value={timeRange} onChange={e=>e.target.value==='custom'?editDates():onTime(e.target.value)}><option value="7">近7天</option><option value="30">近30天</option><option value="90">近90天</option><option value="all">全部时间</option><option value="custom">自定义</option></select>}</div>}
   {error&&<p className="query-error">{error}<Button kind="text small" onClick={onRetry}>重试</Button></p>}
  </div>
  <div className="queue">{items.map((p:any)=>{const editing={pending:pendingEdit(p,mode),todos:[{stage:mode,label:mode==='facts'?'待核对资料':mode==='listing'?'待确认文案':'待提交图需'}]};return <button className={'product-card '+(p.id===selected?'active':'')} key={p.id} disabled={busy} onClick={()=>select(p.id)}>
   <div className="card-row"><PreviewThumb variant="inline" id={p.thumbnail_id} name={p.name}/><div><h3>{p.name}</h3><p className="code">{p.code} · {p.site}</p></div></div>
   <div className="card-bottom edit-queue-status"><div className="edit-queue-badges">{(legacyInFlight(p)||legacyArchived(p,mode))?<span className="pill blue">原流程 · {labels[p.task.state]}</span>:editing.pending?editing.todos.map(t=><span className="pill amber" key={t.stage}>{t.label}</span>):<span className="pill green">{mode==='facts'?'资料已确认':mode==='listing'?'文案已确认':'图需已提交'}</span>}</div><span className="queue-owner">{p.owner_name||'未绑定运营'}{p.task?.urgent?' · 加急':''}</span></div>
   {scope==='all'&&p.created_at&&<small className="queue-entered">录入时间 {new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date(p.created_at))}</small>}
  </button>})}
  {items.length===0&&<div className="empty"><Icon name="search"/><p>{loading?'正在加载任务…':scope==='pending'&&!query?'暂无待编辑商品':'暂无匹配商品'}</p>{scope==='pending'&&<Button kind="text small" disabled={busy} onClick={()=>onScopeChange('all')}>查看全部任务</Button>}{query&&<Button kind="text small" onClick={historySearch}>搜索刊登历史 →</Button>}</div>}</div>
  <div className="queue-footer"><Pagination compact page={page} loading={loading} onPage={onPage}/></div>
  {dateOpen&&<Modal title="自定义时间范围" onClose={()=>setDateOpen(false)} footer={<><Button onClick={()=>setDateOpen(false)}>取消</Button><Button kind="primary" onClick={()=>{if(!start||!end||start>end){setDateError('请选择有效起止日期');return}onTime('custom',start,end);setDateOpen(false)}}>应用筛选</Button></>}><div className="date-range-fields"><label>开始日期<input type="date" value={start} onChange={e=>setStart(e.target.value)}/></label><label>结束日期<input type="date" value={end} onChange={e=>setEnd(e.target.value)}/></label></div>{dateError&&<p role="alert">{dateError}</p>}</Modal>}

 </aside>
}
export const imageStatus=(r:any)=>r.task?.state==='accepted'&&r.delivery?.result==='accepted'?(r.publication_count?(r.images_uploaded?'已补图片':'待补图片'):'图片已就绪'):(labels[r.task?.state]||'尚未提交制作');
export function Gallery({ids=[],assets=[],zoom,notes={},editNotes,onNotes,remove}:any){return <div className="prototype-gallery">{ids.map((id:string,i:number)=>{const a=assets.find((a:any)=>a.id===id);return <article key={id}><button className="gallery-preview" aria-label={'放大 '+(a?.name||i+1)} onClick={()=>zoom(id,ids)}><SecureImage src={'/api/assets/'+id+'?size=preview'} alt={a?.name||'商品原图'}/><span><Icon name="search"/>放大</span></button><div><strong title={a?.name}>{a?.name||'原图'}</strong>{remove?<Button kind="text small" onClick={()=>remove(id)}>移除</Button>:<DownloadLink path={'/api/assets/'+id+'?download=true'} aria-label={'下载 '+a?.name}><Icon name="download"/></DownloadLink>}</div>{editNotes?<label className="image-repair-field">返修意见（选填）<textarea aria-label={(a?.name||i+1)+' 返修意见'} rows={2} value={notes[id]||''} onChange={e=>onNotes({...notes,[id]:e.target.value})} placeholder="填写这张图片需要调整的内容"/></label>:notes[id]?<section className="image-repair-readonly"><small>返修意见</small><p>{notes[id]}</p></section>:null}</article>})}</div>}
export function ArtworkPage({market,replaceImage,reuseControl,readOnly=false,mode,onJump,error,beforeLeave,data,task,packet,people,user,canEdit,lead,artist,busy,command,assign,upload,uploadIds,setUploadIds,note,setNote,copy,zoom}:any){
 const [person,setPerson]=useState(''),[dialog,setDialog]=useState(''),[reason,setReason]=useState('');
 const own=task?.assignee_id===user.id,delivery=data.deliveries.find((d:any)=>d.id===task?.current_delivery_id),brief=data.versions.find((v:any)=>v.id===task?.brief_version)?.body||{},facts=artworkFacts(data,task),canReview=!readOnly&&mode==='review'&&canEdit&&!own&&task?.state==='pending';
 const deliveryStatusId = useId();
 const plannedImages = briefImageCount(brief);
 const selectedImages = uploadIds.length;
 const requiredImages = market ? plannedImages : 1;
 const imageGap = requiredImages - selectedImages;
 let deliveryBlockReason = '';
 if (busy) {
  deliveryBlockReason = '正在处理，请稍候。';
 } else if (market && selectedImages > MAX_MARKET_DELIVERY_IMAGES) {
  deliveryBlockReason = `本站最多可交付 ${MAX_MARKET_DELIVERY_IMAGES} 张，请移除 ${selectedImages - MAX_MARKET_DELIVERY_IMAGES} 张。`;
 } else if (market && imageGap > 0) {
  deliveryBlockReason = `还差 ${imageGap} 张，请补齐后提交。`;
 } else if (selectedImages === 0) {
  deliveryBlockReason = '请先上传原图。';
 }
 const [notes,setNotes]=useState<any>(delivery?.image_notes||{}),[reviewNote,setReviewNote]=useState(delivery?.review_note||'');
 const [saveState,setSaveState]=useState<ReviewSaveState>({dirty:false,saving:false,error:''}),[composing,setComposing]=useState(false),[submitting,setSubmitting]=useState(false);
 const composition=useRef(false),submission=useRef(false),draftSave=useRef<ReturnType<typeof createReviewDraft>|null>(null);
 if(!draftSave.current)draftSave.current=createReviewDraft({value:{image_notes:delivery?.image_notes||{},note:delivery?.review_note||''},revision:task?.revision||0,changed:setSaveState,write:async(revision,value,idempotencyKey)=>{
  const response=await apiFetch('/api/artwork/'+task.id+'/save-review',{method:'POST',signal:AbortSignal.timeout(15000),headers:{'Content-Type':'application/json','Idempotency-Key':idempotencyKey},body:JSON.stringify({revision,data:{delivery_id:delivery.id,...value,...(market?{site:market.site,market_revision:revision}:{})}})});const r=await response.json();
  const updated=r.tasks.find((t:any)=>t.id===task.id);if(!updated)throw new Error('未能确认意见保存结果，请重试');return {revision:market?r.task_markets.find((m:any)=>m.task_id===task.id&&m.site===market.site).revision:updated.revision};
 }});
 const reviewDraft=draftSave.current;
 const changeNotes=(value:any)=>{setNotes(value);reviewDraft.update({...reviewDraft.value(),image_notes:value})};
 const changeReviewNote=(value:string)=>{setReviewNote(value);reviewDraft.update({...reviewDraft.value(),note:value})};
 const currentNotes=JSON.stringify([notes,reviewNote]);
 useEffect(()=>()=>reviewDraft.stop(),[reviewDraft]);
 useEffect(()=>{if(task?.revision!==reviewDraft.revision()&&reviewDraft.reset({image_notes:delivery?.image_notes||{},note:delivery?.review_note||''},task?.revision||0)){setNotes(delivery?.image_notes||{});setReviewNote(delivery?.review_note||'')}},[task?.revision,delivery?.id]);
 async function saveReviewDraft(){if(!canReview)return true;if(composition.current||submission.current)return false;return reviewDraft.flush()}
 useEffect(()=>{beforeLeave.current=saveReviewDraft;return()=>{beforeLeave.current=null}},[canReview,reviewDraft]);
 useEffect(()=>{if(!canReview||!saveState.dirty||saveState.saving||saveState.error||busy||composing||submitting)return;const timer=setTimeout(()=>reviewDraft.save(),REVIEW_SAVE_DELAY);return()=>clearTimeout(timer)},[currentNotes,saveState.dirty,saveState.saving,saveState.error,busy,canReview,composing,submitting]);
 async function review(result:string){if(submission.current||composition.current)return;submission.current=true;setSubmitting(true);try{if(!await reviewDraft.flush())return;return await command('review',{delivery_id:delivery.id,result,...reviewDraft.value()},reviewDraft.revision())}finally{submission.current=false;setSubmitting(false)}}

 const waiting=Number(people.find((p:any)=>p.id===user.id)?.waiting||0),eligible=people.filter((p:any)=>p.eligible),canClaim=artist&&eligible.some((p:any)=>p.id===user.id)&&waiting<2;
 const currentDelivery=(delivery&&<section className="delivery-section" onCompositionStartCapture={()=>{composition.current=true;setComposing(true)}} onCompositionEndCapture={()=>{composition.current=false;setComposing(false)}}><div className="section-divider"><h3>当前交付 · 第 {delivery.market_version||delivery.version} 版</h3><span className={'pill '+(delivery.result==='accepted'?'green':delivery.result==='rejected'?'amber':'blue')}>{delivery.result==='accepted'?'验收通过':delivery.result==='rejected'?'需返修':'待验收'}</span></div><Gallery ids={delivery.asset_ids} assets={data.assets} zoom={zoom} notes={canReview?notes:delivery.image_notes} editNotes={canReview} onNotes={changeNotes}/><p className="subtext">{delivery.delivered_by_name&&'交付美工 · '+delivery.delivered_by_name}</p><p className="subtext">{delivery.note}</p>{!canReview&&delivery.review_note&&<div className="note-box">整体意见：{delivery.review_note}</div>}{canReview&&<section className="review-box"><h3>成品图验收</h3><Field label="整体意见（选填）" rows={3} value={reviewNote} onChange={changeReviewNote}/><span className="review-save-hint">{saveState.error?'保存失败，意见已保留：'+saveState.error:saveState.saving?'正在静默保存…':saveState.dirty?'输入结束后自动保存':'意见已保存'}</span><div className="live-actions">{saveState.error&&<Button disabled={busy||submitting||saveState.saving} onClick={saveReviewDraft}>重试保存意见</Button>}<Button disabled={busy||submitting||composing||(!reviewNote.trim()&&!Object.values(notes).some((v:any)=>v.trim()))} onClick={()=>review('rejected')}>退回返修</Button><Button kind="primary" disabled={busy||submitting||composing} onClick={()=>review('accepted')}>验收通过</Button></div></section>}{delivery.result==='accepted'&&<div className="live-actions">{!readOnly&&mode==='review'&&canEdit&&!own&&<Button disabled={busy} onClick={()=>setDialog('cancel-review')}>取消验收</Button>}<DeliveryDownload id={delivery.id}><Icon name="download"/>整套下载</DeliveryDownload></div>}{delivery.canceled_reviews?.length>0&&<details className="disclosure"><summary>已取消验收记录 · {delivery.canceled_reviews.length} 次</summary>{delivery.canceled_reviews.map((r:any,i:number)=><p key={i}>{dateText(r.canceled_at)} · 已取消验收通过 · {r.review_note}</p>)}</details>}</section>);
 return <>
 {mode==='tasks'&&<div className="live-actions">{own&&artist&&<Button kind="primary" onClick={()=>onJump('mine',data.item.id)}>去我的制图</Button>}{canEdit&&!own&&delivery&&<Button kind="primary" onClick={()=>onJump('review',data.item.id)}>查看交付</Button>}</div>}<div className="task-detail-summary"><span>执行美工 <strong>{task?.assignee_name||people.find((p:any)=>p.id===task?.assignee_id)?.name||(task?.assignee_id?'原执行美工':'公共待认领')}</strong></span><span>交付日期 <strong>{task?.due_date||'未设置'}</strong></span><span>策划建议 <strong>{plannedImages} 张</strong></span><span>制作批次 <strong>{task?.batch}</strong></span><span className="pill blue">{labels[task?.state]}</span></div>
 {mode==='review'&&currentDelivery}
 <div className="section-head"><h2><Icon name="file"/>本批次图需与素材</h2>{(artist||readOnly||(mode==='tasks'&&user.roles?.includes('admin')))&&<Button icon="copy" kind="soft" onClick={()=>copy(packet)}>一键复制图需到ChatGPT</Button>}</div>
 <BriefReview issues={textIssues(packet,data.brief_policy)}/><section className="original-brief"><div className="brief-heading"><h3>原始图需</h3><span className="subtext">运营已确认 · 本批次制作依据</span></div>{task?.legacy_takeover&&data.legacy_brief?<div className="candidate-block">{data.legacy_brief}</div>:<div className="brief-grid">{briefFields.map(([k,l])=><article key={k}><h4>{l}</h4><p>{brief[k]||'未填写'}</p></article>)}</div>}</section>
 <div className="demo-source-links">{Array.from(new Set([...(brief.references||[]),...(data.document.body.sources||[]).map((s:any)=>s.url),...(facts.components||[]).map((r:any)=>r.url)])).filter((url:any)=>/^https:\/\//.test(url)).map((url:any,i)=><a key={url} className="button text small" href={url} target="_blank" rel="noreferrer"><Icon name="external"/>{url.includes('1688.com')?'1688货源':'参考链接'} {i+1}</a>)}</div>
 {(facts.components||[]).filter((r:any)=>r.image_asset_ids?.length).map((r:any)=><details className="disclosure" key={r.id}><summary>{r.name} · {r.specification} · 组成产品图</summary><Gallery ids={r.image_asset_ids} assets={data.assets} zoom={zoom}/></details>)}
 <div className="brief-heading"><h3>套图策划建议</h3><Help text={market ? `本站至少交付 ${requiredImages} 张，须包含本批次图需中的主图和副图。` : '本批次已确认的策划建议，交付张数按实际内容确定，至少 1 张。'}/></div><div className="plans prototype-plans">{(brief.plans||[]).map((p:any,i:number)=><article className="plan-card" key={i}><div className="plan-top"><span className="plan-index">{String(i+1).padStart(2,'0')}</span><h3>{p.purpose}</h3></div><p>{p.composition}</p><div className="plan-copy"><small>{market?'本站图中文字':'图中文字'}</small><span>{(market?brief.market_texts?.[market.site]?.[i]:p.text)||'不添加文字'}</span></div></article>)}</div>
 {mode==='tasks'&&task?.state==='pool'&&(artist||lead)&&<div className="task-action-card"><div><h3>公共待认领</h3><p>确认可以承接后认领，或由负责人指派。</p></div><div className="detail-action-buttons">{artist&&<Button kind="primary" disabled={busy||!canClaim} onClick={()=>command('claim')}>认领任务</Button>}{lead&&<><select aria-label="执行美工" value={person} onChange={e=>setPerson(e.target.value)}><option value="">选择在职美工</option>{eligible.map((p:any)=><option key={p.id} value={p.id}>{p.name}</option>)}</select><Button disabled={busy||!person} onClick={()=>assign(person,[task])}>指派任务</Button></>}</div></div>}
 {!readOnly&&mode==='mine'&&own&&task?.state==='waiting'&&<div className="task-action-card"><h3>准备开始制图</h3><div className="detail-action-buttons">{!data.handoff_asset_ids?.length&&<Button kind="text" onClick={()=>setDialog('return')}>退回公共池</Button>}<Button kind="primary" disabled={busy} onClick={()=>command('start')}>开始制图</Button></div></div>}
 {!readOnly&&canEdit&&['pool','waiting'].includes(task?.state)&&<div className="live-actions"><Button disabled={busy} onClick={()=>setDialog('withdraw')}>撤回图需</Button></div>}
 {mode!=='review'&&currentDelivery}
 {!readOnly&&mode==='mine'&&own&&['working','revision'].includes(task?.state)&&<section className="delivery-section">
  <div className="section-divider"><h3>{task.state==='revision'?'上传返修原图':'上传交付原图'}</h3></div>
  <label className="live-upload" onDragOver={e=>e.preventDefault()} onDrop={e=>{e.preventDefault();if(!busy)upload(Array.from(e.dataTransfer.files))}}><Icon name="upload"/><strong>选择或拖入原图</strong><span>JPEG / PNG / WebP · 单张小于20 MB</span><input aria-label="上传交付原图" type="file" multiple disabled={busy} accept="image/jpeg,image/png,image/webp" onChange={e=>{upload(Array.from(e.target.files||[]));e.target.value=''}}/></label>
  {reuseControl}
  <Gallery ids={uploadIds} assets={data.assets} zoom={zoom} remove={(id:string)=>setUploadIds((old:string[])=>old.filter(x=>x!==id))}/>
  {market&&<div className="multi-target-checks">{uploadIds.map((id:string,i:number)=><span key={id}>{String(i+1).padStart(2,'0')} {i===0?'主图':'副图'}{replaceImage&&<label className="button text small">替换<input type="file" aria-label={'替换图片 '+(i+1)} hidden disabled={busy} accept="image/jpeg,image/png,image/webp" onChange={e=>{if(e.target.files?.[0])void replaceImage(i,e.target.files[0]);e.target.value=''}}/></label>}<Button kind="text small" disabled={busy||i===0} onClick={()=>setUploadIds((old:string[])=>{const next=[...old];[next[i-1],next[i]]=[next[i],next[i-1]];return next})}>前移</Button><Button kind="text small" disabled={busy||i===uploadIds.length-1} onClick={()=>setUploadIds((old:string[])=>{const next=[...old];[next[i],next[i+1]]=[next[i+1],next[i]];return next})}>后移</Button></span>)}</div>}
  <Field label="交付说明（选填）" rows={2} value={note} onChange={setNote}/>
  <div className="live-actions">
   <div className="delivery-submit-status" id={deliveryStatusId} role="status">
    <span>{market ? `本站至少交付 ${requiredImages} 张` : '至少上传 1 张'} · 已选 {selectedImages} 张</span>
    {deliveryBlockReason&&<strong>{deliveryBlockReason}</strong>}
   </div>
   <Button kind="primary" disabled={Boolean(deliveryBlockReason)} aria-describedby={deliveryStatusId}
    onClick={()=>command('deliver',{asset_ids:uploadIds,note})}>提交交付</Button>
  </div>
 </section>}
 {mode==='mine'&&own&&!readOnly&&['working','revision'].includes(task?.state)&&data.handoff_asset_ids?.length>0&&<details className="disclosure" open><summary>交接原文件</summary>
  {data.handoff_asset_ids.map((id:string)=>{const asset=data.assets.find((a:any)=>a.id===id);return asset&&<div key={id} className="live-actions"><DownloadLink path={'/api/assets/'+id+'?download=true'}>{asset.name}</DownloadLink>
   {asset.mime.startsWith('image/')&&<Button kind="text small" disabled={busy||uploadIds.includes(id)} onClick={()=>setUploadIds([...uploadIds,id])}>加入本次交付</Button>}</div>})}</details>}
 {data.deliveries.filter((d:any)=>d.task_id===task?.id&&d.id!==delivery?.id).length>0&&<details className="disclosure"><summary>交付历史</summary>{data.deliveries.filter((d:any)=>d.task_id===task?.id&&d.id!==delivery?.id).map((d:any)=><section key={d.id}><h3>第 {d.market_version||d.version} 版 · {d.result==='accepted'?'已通过':d.result==='rejected'?'需返修':'已取消验收'}</h3><Gallery ids={d.asset_ids} assets={data.assets} zoom={zoom} notes={d.image_notes}/><small>{d.delivered_by_name&&'交付美工 · '+d.delivered_by_name}</small><p>{d.review_note}</p></section>)}</details>}
 {data.assets.filter((a:any)=>(a.source_url||'').startsWith('feishu-legacy:')&&!a.mime.startsWith('image/')).length>0&&<details className="disclosure"><summary>原流程历史附件</summary><div className="live-actions">{data.assets.filter((a:any)=>(a.source_url||'').startsWith('feishu-legacy:')&&!a.mime.startsWith('image/')).map((a:any)=><DownloadLink key={a.id} className="button" path={'/api/assets/'+a.id+'?download=true'}>{a.name}</DownloadLink>)}</div></details>}
 <details className="disclosure"><summary>任务记录</summary><ol className="task-history">{(data.history||[]).filter((h:any)=>h.action.startsWith('artwork.')).map((h:any)=><li key={h.id}>{dateText(h.created_at)} · {h.actor_name} · {({'artwork.handoff':handoffHistoryLabel(h.detail),'artwork.publish':'提交图需','artwork.claim':'认领任务','artwork.assign':'指派任务','artwork.start':'开始制图','artwork.return':'退回公共池','artwork.deliver':'提交交付','artwork.review':'验收：'+(h.detail.result==='accepted'?'通过':'返修'),'artwork.cancel-review':'取消验收','artwork.save-review':'保存验收意见','artwork.withdraw':'撤回图需'} as any)[h.action]||'更新任务'}</li>)}</ol></details>
 {!readOnly&&dialog&&<Modal title={dialog==='return'?'退回公共池':dialog==='withdraw'?'撤回图需':'取消本次验收'} onClose={()=>setDialog('')} footer={<><Button onClick={()=>setDialog('')}>取消</Button><Button kind="primary" disabled={busy||(dialog==='return'&&!reason.trim())} onClick={async()=>{if(await command(dialog,{reason,delivery_id:delivery?.id}))setDialog('')}}>确认{dialog==='return'?'退回':dialog==='withdraw'?'撤回':'取消验收'}</Button></>}>{error&&<p className="note-box" role="alert">{error}</p>}<p>{dialog==='return'?'未开工任务退回公共池后，可由其他在职美工认领。':dialog==='withdraw'?'撤回后修改资料并重新提交制作。':'当前交付将退回待验收，图片和历史保留，误验收不计入首验统计；如已登记补图，需要重新核对。'}</p>{dialog==='return'&&<Field label="退回原因" rows={3} value={reason} onChange={setReason}/>}</Modal>}
 </>
}
