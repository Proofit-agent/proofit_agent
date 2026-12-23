// 내 정보의 이력서. 원본 파일은 저장하지 않고, 파일에서 읽은 글과 파일 이름만 다룬다.
const MAX_NAME = 200; // 서버 한도와 같다

// 서버처럼 앞뒤 공백을 빼고, 길면 확장자가 남게 앞을 자른다
export const fileName = (name) => Array.from((name || "").trim()).slice(-MAX_NAME).join("").trim();

// 화면에서 고치는 중인 이력서. 저장본과 글도 파일도 같으면 고친 것이 없어 null이다.
// moved: 고치는 동안 저장본이 바뀌었으면, 우연히 같아져도 사용자가 고를 때까지 남긴다
export function nextDraft(old, saved, { text, file, warning }, moved = false) {
  const name = fileName(file) || null;
  if (!moved && text === saved.body && name === (saved.file_name ?? null)) return null;
  return { text, file: name, warning: name && warning || "", base: old ? old.base : saved.revision };
}

// 글을 직접 고쳤을 때. 모두 지우고 새로 쓰면 그 파일의 이력서가 아니고, 저장본과 같은 글로 되돌리면 저장본의 파일이다
export function typedDraft(old, saved, text, moved = false) {
  const file = !moved && text === saved.body ? saved.file_name : text.trim() ? (old ? old.file : saved.file_name) : null;
  return nextDraft(old, saved, { text, file, warning: old?.warning }, moved);
}

// 파일 그림에 적을 형식. 파일로 등록하지 않았으면 빈 문자열이다
export const fileType = (name) => /\.(pdf|docx|txt|md)$/i.exec(name || "")?.[1].toUpperCase() || "";
