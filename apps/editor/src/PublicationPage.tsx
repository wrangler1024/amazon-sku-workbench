import DeliveryDownload from './DeliveryDownload';
import React,{useEffect,useRef,useState} from 'react';
import {Button,Field,Icon,Modal} from './prototype/ui';
import {dateText,fullCopy} from './api';
import {ListingView} from './EditorPages';
import {listingFields,matchingListingReview} from './listingQuality';
import {focusReviewHit} from './ListingCopyReview';
import type {ReviewHit} from './listingInternalReview';
import {Gallery} from './TaskPages';
export default function PublicationPage({marketSite,mode,onJump,data,task,canEdit,busy,command,copy,zoom,initialVersion,registerNow,openArtwork,error,focusRequest,onFocusHandled}:any){
 const images=mode==='imagePublication',target=data.publication_target;
 const latest=data.publications.find((p:any)=>!p.withdrawn_at&&p.target_id===target?.id),confirmed=data.document.listing_version;
 const receipts=data.image_receipts.filter((r:any)=>marketSite?r.marketplace===marketSite:!r.marketplace);
 const registration=receipts.find((r:any)=>!r.invalidated_at&&!r.withdrawn_at);
 const delivery=data.deliveries.find((d:any)=>d.id===task?.current_delivery_id&&d.result==='accepted'&&task?.state==='accepted');
 const uploaded=delivery&&registration?.delivery_id===delivery.id,needs=confirmed&&confirmed!==latest?.listing_version;
 const [versionId,setVersionId]=useState(''),[dialog,setDialog]=useState(''),[pub,setPub]=useState({store:'',msku:'',asin:''}),[reason,setReason]=useState('误点确认'),[customReason,setCustomReason]=useState('');
 const listingRef=useRef<HTMLDivElement>(null);
 const [queuedFocus,setQueuedFocus]=useState<{id:string;hit:ReviewHit}|null>(null);
 useEffect(()=>{
  if(!focusRequest)return;
  if(!data.versions.some((entry:any)=>entry.id===focusRequest.id))return;
  setVersionId(focusRequest.id);
  setQueuedFocus(focusRequest);
  onFocusHandled();
 },[focusRequest,data.versions]);
 useEffect(()=>{
  if(!queuedFocus||queuedFocus.id!==versionId)return;
  focusReviewHit(listingRef.current,queuedFocus.hit);
  setQueuedFocus(null);
 },[queuedFocus,versionId]);
 function copyVersion(id:string){
  const body=data.versions.find((entry:any)=>entry.id===id)?.body;
  return copy(fullCopy(body),{fields:listingFields(body),locate:(hit:ReviewHit)=>{
   setVersionId(id);
   setQueuedFocus({id,hit});
  }});
 }
 const value=data.versions.find((v:any)=>v.id===versionId)?.body;
 useEffect(()=>{setVersionId(initialVersion==='registered'&&latest?latest.listing_version:confirmed||latest?.listing_version);setPub({store:target?.store||'',msku:target?.msku||data.item.code,asin:target?.asin||''})},[data.item.id,initialVersion,target?.id]);
 useEffect(()=>{if(registerNow)setDialog('publication')},[registerNow]);
 const withdrawal=(r:any)=>r.withdrawn_at?<p className="note-box">登记已撤回 · {r.withdrawn_by_name||'运营'} · {dateText(r.withdrawn_at)}<br/>原因：{r.withdrawal_reason}</p>:r.invalidated_at?<p className="note-box">验收已取消，需重新核对图片</p>:null;
 async function submit(){let r;if(dialog==='withdraw'){r=await command('withdraw-publication',{kind:images?'images':'copy',registration_id:(images?registration:latest)?.id,reason:reason==='其他原因'?customReason:reason})}else if(dialog==='images'){r=await command('image-receipt',{delivery_id:delivery.id})}else r=await command('publication',pub);if(r){setDialog('');setVersionId(r.document.listing_version||latest?.listing_version)}}
 return <>
 <div className="section-head"><h2>{images?'图片刊登':'文案刊登'}</h2><Button kind="soft small" onClick={()=>onJump(images?'copyPublication':'imagePublication')}>去{images?'文案刊登':'图片刊登'}</Button></div>
 {!images&&target&&<div className="note-box neutral">{[target.store,target.msku,target.asin].filter(Boolean).join(' · ')}</div>}
 {!images?<><div className="section-divider"><h3>{versionId===confirmed?'最新确认版':'登记版'} Listing 文案</h3><div className="publication-copy-actions">{confirmed&&latest&&confirmed!==latest.listing_version&&<select aria-label="查看文案版本" value={versionId} onChange={e=>setVersionId(e.target.value)}><option value={confirmed}>最新确认版</option><option value={latest.listing_version}>已登记版</option></select>}<Button icon="copy" kind="soft" disabled={!value} onClick={()=>copyVersion(versionId)}>复制完整文案</Button></div></div><ListingView sectionRef={listingRef} value={value} copy={copy} policy={data.listing_policy} review={matchingListingReview(value,data.jobs)} compact/><div className="live-actions">{latest&&canEdit&&<Button disabled={busy} onClick={()=>setDialog('withdraw')}>撤回刊登登记</Button>}{needs&&<Button kind="primary" disabled={!canEdit||busy} onClick={()=>setDialog('publication')}>{'确认已刊登'}</Button>}</div></>:delivery?<><div className="section-divider"><h3>已验收成品图 · 第 {delivery.version} 版 · {delivery.asset_ids.length} 张</h3><DeliveryDownload id={delivery.id}><Icon name="download"/>整套下载</DeliveryDownload></div><Gallery ids={delivery.asset_ids} assets={data.assets} zoom={zoom}/><div className="live-actions">{registration&&canEdit&&<Button disabled={busy} onClick={()=>setDialog('withdraw')}>撤回图片登记</Button>}{uploaded?<span className="pill green">本版图片已刊登</span>:<Button disabled={!canEdit||busy} kind="primary" onClick={()=>{setDialog('images')}}>确认图片已刊登</Button>}</div></>:<div className="empty"><Icon name="image"/><h3>图片尚未验收完成</h3><p>文案可先在后台刊登，图片验收后再下载补充。</p>{task&&<Button kind="soft" onClick={openArtwork}>查看制图进度</Button>}</div>}
 {!images&&!!data.publications.length&&<details className="disclosure"><summary>文案刊登记录 · {data.publications.length} 次</summary>{data.publications.map((p:any)=><section className="publication-history" key={p.id}><h3>{[p.store,p.msku].filter(Boolean).join(' · ')} {p.id===latest?.id?' · 当前有效登记':''}</h3><p>{p.created_by_name} · {dateText(p.created_at)} · {p.receipt}</p>{withdrawal(p)}<Button kind="text small" onClick={()=>setVersionId(p.listing_version)}>查看该版文案</Button><Button kind="text small" onClick={()=>copyVersion(p.listing_version)}>复制该版文案</Button></section>)}</details>}
 {images&&!!receipts.length&&<details className="disclosure"><summary>图片刊登记录 · {receipts.length} 次</summary>{receipts.map((r:any)=><section className="publication-history" key={r.id}><h3>制作批次 {r.batch} · 第 {r.version} 版{r.id===registration?.id?' · 当前刊登版':''}</h3><p>{r.created_by_name} · {dateText(r.created_at)} · {r.receipt}</p>{withdrawal(r)}<DeliveryDownload id={r.delivery_id} className="button text small">下载该版图片</DeliveryDownload></section>)}</details>}
 {dialog&&<Modal title={dialog==='withdraw'?images?'撤回图片刊登登记':'撤回文案刊登登记':dialog==='images'?'确认图片已刊登':'确认已刊登'} onClose={()=>setDialog('')} footer={<><Button onClick={()=>setDialog('')}>取消</Button><Button kind="primary" disabled={busy||!canEdit||(dialog==='withdraw'?reason==='其他原因'&&!customReason.trim():dialog==='images'?false:!pub.msku.trim())} onClick={submit}>{dialog==='withdraw'?'确认撤回':dialog==='images'?'确认图片已刊登':'确认已刊登'}</Button></>}>{error&&<p className="note-box" role="alert">{error}</p>}{dialog==='withdraw'?<><p>仅更正工作台登记状态，保留原登记、图片及验收历史，不会操作亚马逊后台。</p><select aria-label="撤回原因" value={reason} onChange={e=>setReason(e.target.value)}>{['误点确认','后台尚未完成','登记信息有误','其他原因'].map(r=><option key={r}>{r}</option>)}</select>{reason==='其他原因'&&<Field label="撤回说明" value={customReason} onChange={setCustomReason}/>}</>:<><p>{dialog==='images'?'请确认本版图片已在亚马逊后台完成刊登。':'请确认文案已在亚马逊后台保存或完成上架。'}确认后系统自动记录操作人和时间，本页不会自动发布商品。</p>{dialog!=='images'&&<div className="ordinary-form">{[['store','店铺（选填）'],['msku','MSKU'],['asin','ASIN（选填）']].map(([k,l])=><Field key={k} label={l} value={(pub as any)[k]} onChange={(v:string)=>setPub({...pub,[k]:v})}/>)}</div>}</>}</Modal>}
 </>
}
