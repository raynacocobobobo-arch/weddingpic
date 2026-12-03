#!/usr/bin/env node
// 修复：分类封面图 /images/xxx.jpg → 压缩成 /images/xxx.webp，并修正 works.json 的 cover 路径
import { readFile, writeFile, stat } from 'node:fs/promises';
import { join, dirname, extname, basename } from 'node:path';
import { fileURLToPath } from 'node:url';
import sharp from 'sharp';

const ROOT = dirname(fileURLToPath(import.meta.url));
const PUBLIC_IMAGES = join(ROOT, 'public', 'images');
const STORE = join(ROOT, 'data', 'works.json');
const MAX_W = 1600;
const THUMB_W = 480;
const CATS = ['traditional_chinese','coffee_drapery','pink_drapery','new_chinese','forest','european','french_garden','old_money','korean'];

async function main() {
  const parsed = JSON.parse(await readFile(STORE, 'utf8'));
  const works = parsed.works;
  let saved = 0;

  for (const cat of CATS) {
    const src = join(PUBLIC_IMAGES, cat + '.jpg');
    const orig = await stat(src).catch(() => null);
    if (!orig) { console.log('跳过(无jpg):', cat); continue; }
    // 主图 webp
    const mainOut = join(PUBLIC_IMAGES, cat + '.webp');
    await sharp(src).resize({ width: MAX_W, withoutEnlargement: true }).webp({ quality: 80 }).toFile(mainOut);
    // 缩略图
    const thumbOut = join(PUBLIC_IMAGES, cat + '-thumb.webp');
    await sharp(src).resize({ width: THUMB_W, withoutEnlargement: true }).webp({ quality: 75 }).toFile(thumbOut);
    const newSize = (await stat(mainOut)).size;
    saved += orig.size - newSize;
    console.log('✓', cat + '.jpg', `(${(orig.size/1024/1024).toFixed(2)}MB → ${(newSize/1024).toFixed(0)}KB)`);
  }

  // 修正 works.json 的 cover 路径：/uploads/xxx.webp → /images/<cat>.webp
  for (const w of works) {
    if (CATS.includes(w.id)) {
      w.cover = '/images/' + w.id + '.webp';
    }
  }
  await writeFile(STORE, JSON.stringify({ version: 1, works }, null, 2));
  console.log('\n分类封面压缩完成，节省', (saved/1024/1024).toFixed(1), 'MB');
  console.log('works.json cover 已修正为 /images/<cat>.webp');
}

main().catch(e => { console.error('FATAL', e); process.exit(1); });
