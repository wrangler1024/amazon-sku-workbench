import {briefImageCount,emptyBrief} from './briefHelpers.ts';
const emptyListing={title:'',highlights:'',bullets:['','','','',''],description:'',terms:''};
export const EU_TARGETS=['DE','FR','ES','IT','NL'];
export const PLAN_SOURCES=['DE','FR','ES'];
export const marketName:Record<string,string>={DE:'德国',FR:'法国',ES:'西班牙',IT:'意大利',NL:'荷兰'};
export const marketLanguage:Record<string,string>={DE:'德语',FR:'法语',ES:'西班牙语',IT:'意大利语',NL:'荷兰语'};
export function marketDraft(data:any){const plan=data.market_plan;return {targets:[...(data.item.editor_targets||[])],generation_targets:structuredClone(plan?.generation_targets||{listing:data.item.editor_targets||[],brief:data.item.editor_targets||[]}),shared_brief:structuredClone(plan?.shared_brief||emptyBrief),listings:Object.fromEntries(EU_TARGETS.map(s=>[s,structuredClone(plan?.contents.find((r:any)=>r.site===s)?.listing?.bullets?plan.contents.find((r:any)=>r.site===s).listing:emptyListing)])),image_texts:Object.fromEntries(EU_TARGETS.map(s=>[s,[...(plan?.contents.find((r:any)=>r.site===s)?.image_texts||[])]])),listing_reviews:Object.fromEntries(EU_TARGETS.map(s=>[s,plan?.contents.find((r:any)=>r.site===s)?.listing_review||{}]))}}
export function sharedPacket(brief:any,texts:any,sites:string[],sku:string) {
 const imageCount = briefImageCount(brief);
 return [
  'SKU：'+sku,
  '欧洲多站共用图需',
  '目标站点：'+sites.join(' / '),
  `【制作方式】\n共用设计提示词只执行一次，各站沿用同一构图、排版、图片顺序与无字底图，只按语言表替换文字。主图无字。每站至少交付 ${imageCount} 张，须包含图需中的主图和全部副图。`,
  ...[['product','产品与销售组合'],['instructions','使用说明'],['selling_points','卖点总结'],['visual_focus','产品表现重点'],['requirements','共用设计、构图与排版要求']]
   .map(([key,label])=>'【'+label+'】\n'+(brief[key]||'')),
  '【共用套图提示词】\n'+(brief.plans||[]).map((p:any,i:number)=>`${i+1}. ${p.purpose}\n画面要求：${p.composition}\n中文基准文字：${i===0?'无字主图':p.text||'无字'}`).join('\n\n'),
  '【各站图中文字替换表】\n'+Array.from({length:imageCount},(_,i)=>`${i+1}. ${brief.plans?.[i]?.purpose||'图片'}\n`+
   (i===0?'全部站点：无字主图，沿用共用母版':sites.map(s=>`${s} ${marketLanguage[s]}：${texts[s]?.[i]||'无叠加文字'}`).join('\n'))).join('\n\n'),
 ].join('\n\n');
}
// All other market drafts stay intact when applying a selected batch.
export function mergeCandidate(draft:any,candidate:any,kind:string,sites:string[],reviews:any={}){return {...draft,...(kind==='listing'?{listings:{...draft.listings,...Object.fromEntries(sites.map(s=>[s,candidate.listings[s]]))},listing_reviews:{...draft.listing_reviews,...reviews}}:{shared_brief:candidate.shared_brief,image_texts:{...draft.image_texts,...Object.fromEntries(sites.map(s=>[s,candidate.image_texts[s]]))}})}}
export function remapText(oldBrief:any,newBrief:any,texts:any){const old=oldBrief.plans||[],next=newBrief.plans||[];return Object.fromEntries(EU_TARGETS.map(s=>[s,next.map((p:any,index:number)=>{if(old.length===next.length&&old[index]?.text===p.text)return texts[s]?.[index]||'';const i=old.indexOf(p);if(i>=0)return texts[s]?.[i]||'';const same=old.findIndex((v:any)=>v.purpose===p.purpose&&v.composition===p.composition&&v.text===p.text);return same>=0?texts[s]?.[same]||'':''})]))}
