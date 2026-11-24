import React,{useEffect,useId,useRef,useState} from 'react';

type Props = {
 label: string;
 actions: {label: string; onSelect: () => void}[];
 disabled?: boolean;
 header?: boolean;
};

export default function WorkbenchActions({label,actions,disabled,header}:Props){
 const [open,setOpen]=useState(false);
 const root=useRef<HTMLDivElement>(null);
 const trigger=useRef<HTMLButtonElement>(null);
 const id=useId();
 useEffect(()=>{
  if(!open)return;
  const dismiss=(event:PointerEvent)=>{if(!root.current?.contains(event.target as Node))setOpen(false)};
  document.addEventListener('pointerdown',dismiss);
  return()=>document.removeEventListener('pointerdown',dismiss);
 },[open]);
 return <div className="workbench-overflow" ref={root}
  onBlur={event=>{if(!event.currentTarget.contains(event.relatedTarget))setOpen(false)}}
  onKeyDown={event=>{if(event.key==='Escape'&&open){event.stopPropagation();setOpen(false);trigger.current?.focus()}}}>
  <button type="button" ref={trigger} aria-label={label} aria-expanded={open} aria-controls={id}
   className={header?'ghost-button more-button':'button'} disabled={disabled} onClick={()=>setOpen(value=>!value)}>
   {header?'···':'更多'}
  </button>
  <div id={id} className="workbench-overflow-panel" hidden={!open}>
   {actions.map(action=><button key={action.label} type="button" disabled={disabled} onClick={()=>{
    setOpen(false);
    trigger.current?.focus();
    action.onSelect();
   }}>{action.label}</button>)}
  </div>
 </div>;
}
