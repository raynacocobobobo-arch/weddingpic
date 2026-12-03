#!/usr/bin/env node
// 批量压缩婚礼站点存量图片：原图→webp(1600px)+缩略图(480px)，更新 works.json
// 用法: node compress_legacy.mjs
import { readFile, writeFile, mkdir, readdir, rename, stat } from 'node:fs/promises';
import { existsSync } from 'node:fs';
import { join, dirname, extname, basename } from 'node:path';
import { fileURLToPath } from 'node:url';
import sharp from 'sharp';

const ROOT = dirname(fileURLToPath(import.meta.url));
const DATA = join(ROOT, 'data');
const UPLOAD = join(DATA, 'uploads');
const STORE = join(DATA, 'works.json');
const THUMB_DIR = join(UPLOAD, 'thumbs');
const MAX_W = 1600;
const THUMB_W = 480;

async function main() {
  await mkdir(THUMB_DIR, { recursive: true });
  const parsed = JSON.parse(await readFile(STORE, 'utf8'));
  const works = parsed.works;
  const touched = new Set(); // 收集所有 src，避免重复处理

  // 收集所有图片路径
  for (const w of works) {
    if (w.cover) touched.add(w.cover);
    for (const d of (w.details || [])) if (d.src) touched.add(d.src);
  }

  let processed = 0, failed = 0, savedBytes = 0;
  for (const src of touched) {
    const name = src.slice('/uploads/'.length); // 去掉前缀
    const file = join(UPLOAD, name);
    if (!existsSync(file)) { console.log('跳过(文件不存在):', name); continue; }
    const ext = extname(name).toLowerCase();
    // 已经是 webp 且不是压缩产物则跳过（本批次全压一遍，webp 也重压确保统一）
    try {
      const st = await stat(file);
      const origSize = st.size;
      // 缩略图
      const thumbName = basename(name, ext) + '.webp';
      const thumbOut = join(THUMB_DIR, thumbName);
      await sharp(file).resize({ width: THUMB_W, withoutEnlargement: true }).webp({ quality: 75 }).toFile(thumbOut);
      // 主图（webp，1600px）
      const mainName = basename(name, ext) + '.webp';
      const mainOut = join(UPLOAD, mainName);
      await sharp(file).resize({ width: MAX_W, withoutEnlargement: true }).webp({ quality: 80 }).toFile(mainOut);
      const newMainSize = (await stat(mainOut)).size;
      savedBytes += origSize - newMainSize;
      processed++;
      console.log('✓', name, '→', mainName, `(${(origSize/1024/1024).toFixed(2)}MB → ${(newMainSize/1024).toFixed(0)}KB)`);
    } catch (e) {
      failed++;
      console.error('✗', name, e.message);
    }
  }

  // 更新 works.json：所有 src 从原扩展名改成 .webp
  for (const w of works) {
    if (w.cover) w.cover = toWebpPath(w.cover);
    for (const d of (w.details || [])) if (d.src) d.src = toWebpPath(d.src);
  }
  await writeFile(STORE, JSON.stringify({ version: 1, works }, null, 2));

  console.log('\n===== 汇总 =====');
  console.log('处理:', processed, '张，失败:', failed, '张');
  console.log('节省空间:', (savedBytes/1024/1024).toFixed(1), 'MB');
  console.log('works.json 已更新为 .webp 路径');
}

function toWebpPath(src) {
  const name = src.slice('/uploads/'.length);
  const ext = extname(name);
  return '/uploads/' + basename(name, ext) + '.webp';
}

main().catch(e => { console.error('FATAL', e); process.exit(1); });
