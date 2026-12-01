import type {BriefPolicy} from './briefPolicy.ts';

export type ReviewHit = {field:string; start:number; end:number; text:string};
export type CopyScope = {fields:[string,string][]; locate?:(hit:ReviewHit)=>void};

export class InternalReviewCopyError extends Error {
 readonly hits:ReviewHit[];
 constructor(hits:ReviewHit[]) {
  super('文案含内部待核内容，已阻止复制');
  this.hits=hits;
 }
}

export function internalReviewHits(value:string,policy:BriefPolicy|undefined,field:string):ReviewHit[] {
 const original=value.normalize('NFKC');
 const text=maskLineBreaks(original);
 const hits:ReviewHit[]=[];
 for(const rule of policy?.checks||[]){
  if(rule.code!=='internal_review')continue;
  const matches=text.matchAll(new RegExp(rule.pattern,'giu'));
  for(const match of matches){
   const range=originalRange(value,original,match.index,match.index+match[0].length);
   hits.push({field,start:range[0],end:range[1],text:value.slice(...range)});
  }
 }
 return hits.sort((a,b)=>a.start-b.start).filter((hit,index,all)=>index===0||hit.start>=all[index-1].end);
}

// Keep offsets stable for historical descriptions pasted with explicit breaks.
function maskLineBreaks(value:string){
 return value.replace(/<\/?br\s*\/?\s*>|&nbsp;|&#160;|&#xa0;/giu,token=>' '.repeat(token.length));
}

function originalRange(value:string,normalized:string,start:number,end:number):[number,number] {
 if(value===normalized)return [start,end];
 const indices:[number,number][]=[];
 for(const part of new Intl.Segmenter().segment(value)){
  for(let i=0;i<part.segment.normalize('NFKC').length;i++)indices.push([part.index,part.index+part.segment.length]);
 }
 return [indices[start]?.[0]??start,indices[end-1]?.[1]??value.length];
}
