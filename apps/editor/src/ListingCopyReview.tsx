import React,{createContext,useContext,useEffect,useLayoutEffect,useRef,useState} from 'react';
import {Button,Modal} from './prototype/ui';
import {issueLabel} from './briefPolicy';
import type {CopyScope,ReviewHit} from './listingInternalReview';

type CopyBlock = {hits:ReviewHit[]; locate?:CopyScope['locate']};
const ShowCopyBlock=createContext<(block:CopyBlock)=>void>(()=>{});
export const useCopyBlock=()=>useContext(ShowCopyBlock);

export function focusReviewHit(root:ParentNode|null,hit:ReviewHit){
 const target=Array.from(root?.querySelectorAll<HTMLElement>('[data-listing-field]')||[])
  .find(node=>node.dataset.listingField===hit.field);
 if(!target)return false;
 for(let details=target.closest('details');details;details=details.parentElement?.closest('details')||null)
  details.open=true;
 const input=target.querySelector('textarea');
 const mark=Array.from(target.querySelectorAll('mark')).find(node=>node.dataset.start===String(hit.start));
 const focus=input||mark||target;
 focus.scrollIntoView({block:'center'});
 focus.focus({preventScroll:true});
 if(input){
  input.setSelectionRange(hit.start,hit.end);
  if(mark)input.scrollTop+=mark.getBoundingClientRect().top-input.getBoundingClientRect().top-input.clientHeight/3;
 }
 return true;
}

function markHit(mark:HTMLElement):ReviewHit {
 return {field:mark.closest<HTMLElement>('[data-listing-field]')!.dataset.listingField!,
  start:Number(mark.dataset.start),end:Number(mark.dataset.end),text:mark.textContent||''};
}

function selectedMarks(event:ClipboardEvent){
 const target=event.target;
 if(target instanceof HTMLTextAreaElement){
  const field=target.closest('[data-listing-field]');
  if(!field||target.selectionStart===target.selectionEnd)return [];
  return Array.from(field.querySelectorAll<HTMLElement>('mark[data-listing-review]')).filter(mark=>
   Number(mark.dataset.start)<target.selectionEnd&&Number(mark.dataset.end)>target.selectionStart);
 }
 const selection=window.getSelection();
 if(!selection||selection.isCollapsed||!selection.rangeCount)return [];
 const range=selection.getRangeAt(0);
 return Array.from(document.querySelectorAll<HTMLElement>('[data-listing-readonly] mark[data-listing-review]'))
  .filter(mark=>mark.offsetWidth>0&&range.intersectsNode(mark));
}

export function ListingCopyReview({children}:{children:React.ReactNode}){
 const [block,setBlock]=useState<CopyBlock|null>(null);
 const [active,setActive]=useState(0);
 function show(value:CopyBlock){setActive(0);setBlock(value);}
 useEffect(()=>{
  function intercept(event:ClipboardEvent){
   const marks=selectedMarks(event);
   if(!marks.length)return;
   event.preventDefault();
   event.stopImmediatePropagation();
   show({hits:marks.map(markHit),locate:hit=>{
    const mark=marks.find(mark=>markHit(mark).field===hit.field&&Number(mark.dataset.start)===hit.start);
    focusReviewHit(mark?.closest('[data-listing-copy-scope]')||null,hit);
   }});
  }
  document.addEventListener('copy',intercept,true);
  document.addEventListener('cut',intercept,true);
  return ()=>{document.removeEventListener('copy',intercept,true);document.removeEventListener('cut',intercept,true);};
 },[]);
 function locate(){
  const hit=block?.hits[active];
  const action=block?.locate;
  setBlock(null);
  if(hit&&action)requestAnimationFrame(()=>action(hit));
 }
 return <ShowCopyBlock.Provider value={show}>
  {children}
  {block&&<Modal title={<><span className="copy-review-icon" aria-hidden="true">⚠</span>文案含内部待核内容，已阻止复制</>}
   className="listing-copy-review-dialog" onClose={()=>setBlock(null)} footer={<>
    <Button onClick={()=>setBlock(null)}>关闭</Button>
    {block.locate&&<Button kind="primary" onClick={locate}>定位并修改</Button>}
   </>}>
   <ul className="copy-review-hits" aria-label="命中内容">
    {block.hits.map((hit,index)=><li key={index}>
     {block.hits.length>1&&<input type="radio" name="listing-review-hit" aria-label={`${issueLabel(hit.field)} ${hit.text}`}
      checked={active===index} onChange={()=>setActive(index)}/>}
     <strong>{issueLabel(hit.field)}</strong><mark>{hit.text}</mark>
    </li>)}
   </ul>
   <p>请核对这句话涉及的商品信息，处理高亮内容后再复制。</p>
   <p>仍未核实的规格、数量或结论，请先移出买家可见文案。</p>
  </Modal>}
 </ShowCopyBlock.Provider>;
}

function highlighted(text:string,hits:ReviewHit[]){
 let end=0;
 return <>{hits.map(hit=>{
  const before=text.slice(end,hit.start);
  end=hit.end;
  return <React.Fragment key={hit.start}>{before}<mark data-listing-review="" tabIndex={-1}
   data-start={hit.start} data-end={hit.end}>{hit.text}</mark></React.Fragment>;
 })}{text.slice(end)}</>;
}

export function ListingCopyField({field,text,hits,editable,id,label,rows,className,change}:{
 field:string;text:string;hits:ReviewHit[];editable:boolean;id?:string;label?:string;rows:number;
 className?:string;change:(value:string)=>void;
}){
 const mirror=useRef<HTMLDivElement>(null);
 const editor=useRef<HTMLTextAreaElement>(null);
 function align(){
  if(!mirror.current||!editor.current)return;
  mirror.current.scrollTop=editor.current.scrollTop;
  mirror.current.scrollLeft=editor.current.scrollLeft;
 }
 useLayoutEffect(()=>{
  const backdrop=mirror.current,input=editor.current;
  if(!backdrop||!input)return;
  function layout(){
   const style=getComputedStyle(input);
   Object.assign(backdrop.style,{
    width:input.clientWidth+'px',height:input.clientHeight+'px',
    marginTop:style.borderTopWidth,marginLeft:style.borderLeftWidth,
    font:style.font,letterSpacing:style.letterSpacing,lineHeight:style.lineHeight,
    padding:style.padding,tabSize:style.tabSize,overflowWrap:style.overflowWrap,
   });
   align();
  }
  layout();
  const observer=new ResizeObserver(layout);
  observer.observe(input);
  return ()=>observer.disconnect();
 },[text,hits.length]);
 if(!editable)return <p data-listing-field={field} data-listing-readonly="" className="live-copy-text">
  {highlighted(text,hits)}{!text&&'尚未填写'}
 </p>;
 return <div data-listing-field={field} className={hits.length?'listing-marked-field has-review-matches':'listing-marked-field'}>
  {hits.length>0&&<div ref={mirror} className={`listing-marked-mirror ${className||''}`} aria-hidden="true">
   {highlighted(text,hits)}{'\n'}
  </div>}
  <textarea ref={editor} id={id} aria-label={label} className={className} rows={rows}
   value={text} onChange={e=>change(e.target.value)} onScroll={align}/>
 </div>;
}
