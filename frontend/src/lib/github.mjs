// GitHub 입력. 저장소·커밋·PR 주소는 작성자를 고르고, 프로필 주소나 계정 이름은 저장소를 고른다(#116).
// 백엔드 parse_profile과 같은 규칙이다. 계정은 영문·숫자·하이픈 39자까지이고 하이픈으로 시작하지 않는다.
const PROFILE = /^(?:(?:https?:\/\/)?(?:www\.)?github\.com\/)?@?([A-Za-z0-9][A-Za-z0-9-]{0,38})\/?(?:[?#].*)?$/;

export const isProfile = (text) => PROFILE.test(text.trim());

// 양식에 보여 줄 선택지. 프로필이면 { profile: { login, repos } }, 저장소면 기존 작성자 목록을 그대로 돌려준다.
export async function previewGithub(api, works, url) {
  url = url.trim();
  if (isProfile(url)) return { profile: await api(works + "/github/profile/preview", "POST", { url }) };
  return api(works + "/github/preview", "POST", { url });
}

// 등록 요청. 고른 것이 없으면 null을 돌려주고, 화면이 다시 고르라고 알린다.
export function githubRequest(found, url, fields) {
  if (found.profile) {
    const repos = fields.getAll("repos");
    return repos.length ? { path: "/github/profile", body: { url, repos }, label: "@" + found.profile.login } : null;
  }
  const author_ids = fields.getAll("authors");
  return author_ids.length ? { path: "/github", body: { url, author_ids }, label: found.repo } : null;
}
