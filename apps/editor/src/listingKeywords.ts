export const listingKeywordsRequired = '请至少填写 1 个与本品相关的目标站点关键词或词组。';
export const listingKeywordsPurpose = 'AI 会参考这些词，在标题、五点等文案中自然覆盖买家常用的搜索表达。';

const placeholders = new Set([
  'keyword', 'keywords', 'search term', 'search terms', 'search volume',
  '关键词', '核心关键词', '核心词', '搜索词', '搜索量', '月搜索量', '词组',
  '暂无', '无', '待填', '待补充', '待确认', '未填写', '请输入关键词', 'n/a', 'na', 'none', 'null', 'tbd',
]);

export function hasListingKeywords(value: unknown): boolean {
  if (typeof value !== 'string') return false;
  return value.normalize('NFKC').split(/[\n\r,;\t]+/u).some(raw => {
    const term = raw.replace(/^[\s"'“”‘’\u200B-\u200D\uFEFF]+|[\s"'“”‘’\u200B-\u200D\uFEFF]+$/gu, '').toLowerCase();
    return /\p{L}/u.test(term) && !placeholders.has(term) && !/^(?:https?:\/\/|www\.)/u.test(term);
  });
}
