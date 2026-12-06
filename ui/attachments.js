export const MAX_FILES = 4;
export const MAX_ONE = 5 * 1024 * 1024;
export const MAX_TOTAL = 12 * 1024 * 1024;
export const attachmentLimitLabel = "最多 4 个，单个 5 MiB，合计 12 MiB";

export function clipboardFiles(event) {
  const data = event.clipboardData;
  if (data?.files?.length) return [...data.files];
  return Array.from(data?.items || []).filter(i => i.kind === "file").map(i => i.getAsFile()).filter(Boolean);
}

export function readFiles(files, count, remaining) {
  if (count + files.length > MAX_FILES) throw Error("一次最多添加 4 个附件。");
  for (const file of files) {
    if (!file.name || file.name.length > 180) throw Error("附件名称无效。");
    if (file.size > MAX_ONE) throw Error("单个附件不能超过 5 MiB。");
    remaining -= file.size;
  }
  if (remaining < 0) throw Error("附件合计不能超过 12 MiB。");
  return Promise.all(files.map(f => new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve({ name: f.name, size: f.size, data: String(reader.result).split(",", 2)[1], mime: f.type });
    reader.onerror = reader.onabort = () => reject(Error("无法读取文件，文件夹不能作为附件。"));
    reader.readAsDataURL(f);
  })));
}

export const isImage = file => /^image\/(png|gif|webp|jpeg)$/i.test(file.mime || "") || /\.(png|gif|webp|jpe?g)$/i.test(file.name);
