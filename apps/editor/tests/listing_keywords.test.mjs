import assert from 'node:assert/strict';
import test from 'node:test';
import {hasListingKeywords} from '../src/listingKeywords.ts';

test('generation requires a term beyond delimiters, placeholders and common file headers', () => {
  for (const value of [undefined, null, [], '', ' \t\u200b，；', '……', '123,3.14',
    'Keyword,Search Volume\nTBD,100', '核心关键词\t月搜索量\n待补充\t20', 'https://example.test']) {
    assert.equal(hasListingKeywords(value), false, JSON.stringify(value));
  }
});

test('target-market terms can contain spaces, accents, non-Latin letters and model numbers', () => {
  for (const value of ['drawer organizer', 'Keyword\n“Boîte de rangement”', 'Schubladeneinsatz',
    '引き出し収納', 'USB-C', 'CR2032', '待填；organizador de cajones']) {
    assert.equal(hasListingKeywords(value), true, value);
  }
});
