export const MAX_TOTAL = 32 * 1024 * 1024;
export const attachmentLimitLabel = "本机附件上传合计上限为 32 MiB";

export function clipboardFiles(event) {
  const data = event.clipboardData;
  if (data?.files?.length) return [...data.files];
  return Array.from(data?.items || []).filter(i => i.kind === "file").map(i => i.getAsFile()).filter(Boolean);
}

export function readFiles(files, remaining) {
  for (const file of files) {
    if (!file.name || file.name.length > 180) throw Error("附件名称无效。");
    remaining -= file.size;
  }
  if (remaining < 0) throw Error("本机附件上传合计上限为 32 MiB；更大的文件可用路径交给 Claude Code。");
  return Promise.all(files.map(f => new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve({ name: f.name, size: f.size, data: String(reader.result).split(",", 2)[1], mime: f.type });
    reader.onerror = reader.onabort = () => reject(Error("无法读取文件，文件夹不能作为附件。"));
    reader.readAsDataURL(f);
  })));
}

export const isImage = file => /^image\/(png|gif|webp|jpeg)$/i.test(file.mime || "") || /\.(png|gif|webp|jpe?g)$/i.test(file.name);
