import React,{useEffect,useRef,useState} from 'react';
import {api,apiFetch,dateText} from './api';
import ActionFeedback from './ActionFeedback';
import Pagination from './Pagination';
import {Button,Icon,Modal,siteNames} from './prototype/ui';
import './removed-items.css';

type Product = { id:string; code:string; name:string; site:string };
type RemovedItem = Product & {
 revision:number;
 removal_reason:string;
 removed_at:string;
 removed_by_name:string;
 facts_confirmed:boolean;
 restore_block:string|null;
};
type RemovedPage = {items:RemovedItem[];total:number;page:number;pages:number;page_size:number};
export type RestoredItem = Pick<RemovedItem,'id'|'code'|'facts_confirmed'>;

export default function RemovedItems({onClose,onRestored,onView}:{
 onClose:()=>void;
 onRestored:()=>void;
 onView:(item:RestoredItem)=>void;
}){
 const [q,setQuery]=useState('');
 const [page,setPage]=useState(1);
 const [refresh,setRefresh]=useState(0);
 const [read,setRead]=useState<{key:string;page?:RemovedPage;error?:string}>();
 const [target,setTarget]=useState<RemovedItem>();
 const [restored,setRestored]=useState<RestoredItem>();
 const [error,setError]=useState('');
 const [busy,setBusy]=useState(false);
 const running=useRef(false);
 const key=JSON.stringify([q,page,refresh]);
 const result=read?.key===key?read.page:undefined;
 const loadError=read?.key===key?read.error:undefined;
 useEffect(()=>{
  const controller=new AbortController();
  const timer=setTimeout(async()=>{
   const params=new URLSearchParams({q:q.trim(),page:String(page)});
   try{
    const response=await apiFetch('/api/workbench/removed-items?'+params,{signal:controller.signal});
    const value:RemovedPage=await response.json();
    if(!controller.signal.aborted)setRead({key,page:value});
   }catch(e){
    if(!controller.signal.aborted)setRead({key,error:e instanceof Error?e.message:'列表加载失败，请重试'});
   }
  },q?250:0);
  return()=>{clearTimeout(timer);controller.abort()};
 },[key,page,q]);

 const retry=()=>setRefresh(value=>value+1);
 async function restore(){
  if(!target||running.current)return;
  running.current=true;
  setBusy(true);
  setError('');
  try{
   const item:RestoredItem=await api('/api/items/'+target.id+'/restore','POST',{revision:target.revision});
   setRestored(item);
   setTarget(undefined);
   onRestored();
  }catch(e){
   setError(e instanceof Error?e.message:'恢复失败，请重试');
  }finally{
   running.current=false;
   setBusy(false);
   retry();
  }
 }
 function close(){if(!running.current)onClose()}
 return <Modal title={target?'恢复到工作台':'已移除商品'} wide={!target}
  className={target?'item-removal-confirmation':'removed-items-modal'} onClose={close}
  footer={target&&<><Button disabled={busy} onClick={()=>{setTarget(undefined);setError('')}}>取消</Button>
   <Button kind="primary" disabled={busy} onClick={restore}>{busy?'正在恢复…':'确认恢复'}</Button></>}>
  {target?<div className="item-removal-content">
   <strong>{target.name}</strong>
   <p className="subtext">{target.code} · {target.site} {siteNames[target.site]}</p>
   <p>恢复后可在产品资料的「{target.facts_confirmed?'已确认':'待处理'}」查看商品。</p>
   <ActionFeedback inside error={error} onClose={()=>setError('')}/>
  </div>:<>
   {restored&&<div className="item-restored"><span role="status"><Icon name="check"/> {restored.code} 已恢复到工作台</span>
    <Button kind="text small" onClick={()=>onView(restored)}>查看商品</Button></div>}
   <div className="removed-items-toolbar">
    <input type="search" autoFocus aria-label="搜索已移除商品" placeholder="搜索 SKU 或商品名称" maxLength={300}
     value={q} onChange={event=>{setQuery(event.target.value);setPage(1)}}/>
    <span role="status" className="subtext">{result?`共 ${result.total} 个商品`:loadError?'':'正在加载…'}</span>
    <Button kind="small" icon="refresh" onClick={retry}>刷新列表</Button>
   </div>
   {loadError&&<ActionFeedback inside error={loadError} onClose={retry}/>}
   {result?.items.length?<div className="removed-items-scroll">
    <table className="removed-items-table" aria-label="已移除商品列表">
     <thead><tr><th scope="col">商品 / SKU</th><th scope="col">移出原因</th><th scope="col">操作人 / 时间</th><th scope="col">操作</th></tr></thead>
     <tbody>{result.items.map(item=><tr key={item.id}>
      <td><strong>{item.name}</strong><span className="subtext">{item.code} · {item.site} {siteNames[item.site]}</span></td>
      <td className="removed-reason">{item.removal_reason}</td>
      <td>{item.removed_by_name}<time dateTime={item.removed_at} className="subtext">{dateText(item.removed_at)}</time></td>
      <td><Button kind="small" aria-label={'恢复 '+item.code} disabled={!!item.restore_block}
       onClick={()=>{setTarget(item);setError('')}}>恢复</Button>
       {item.restore_block&&<span className="subtext restore-block">{item.restore_block}</span>}</td>
     </tr>)}</tbody>
    </table>
   </div>:result&&<p className="removed-items-empty">{q.trim()?'没有匹配的已移除商品':'暂无已移除商品'}</p>}
   {result&&result.pages>1&&<Pagination page={result} onPage={setPage} compact/>}
  </>}
 </Modal>;
}

export function RemoveItemDialog({item,dirty,taskState,error,busy,onClose,onRemove,onDismissError}:{
 item:Product;
 dirty:boolean;
 taskState?:string;
 error:string;
 busy:boolean;
 onClose:()=>void;
 onRemove:(reason:string)=>void;
 onDismissError:()=>void;
}){
 const [reason,setReason]=useState('');
 const inProgress=taskState==='working'||taskState==='pending'||taskState==='revision';
 const unstarted=taskState==='pool'||taskState==='waiting';
 return <Modal title="移出工作台" className="item-removal-confirmation"
  onClose={()=>{if(!busy)onClose()}}
  footer={<><Button disabled={busy} onClick={onClose}>取消</Button>
   <Button kind="primary" disabled={busy||inProgress||dirty||!reason.trim()} onClick={()=>onRemove(reason.trim())}>
    {busy?'正在移出…':'确认移出'}
   </Button></>}>
  <div className="item-removal-content">
   <strong>{item.name}</strong>
   <p className="subtext">{item.code} · {item.site} {siteNames[item.site]}</p>
   <p>移出后，商品将从工作台队列中隐藏。已保存的草稿、确认版本和历史记录会保留。</p>
   {inProgress?<p role="status" className="note-box">请完成当前制作、验收或返修后再移出。</p>:
    unstarted&&<p className="note-box neutral">未开工的制图任务将撤回，恢复商品后可重新提交图需。</p>}
   {dirty&&<p role="status" className="note-box">请先保存当前草稿，再移出商品。</p>}
   <label className="field">移出原因
    <textarea autoFocus rows={3} maxLength={500} disabled={busy||inProgress||dirty}
     placeholder="填写移出工作台的原因" value={reason} onChange={event=>setReason(event.target.value)}/>
   </label>
   <ActionFeedback inside error={error} onClose={onDismissError}/>
  </div>
 </Modal>;
}
