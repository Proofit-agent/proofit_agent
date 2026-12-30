"use client";
import { Fragment, useEffect, useRef, useState } from "react";
import {
  House,
  ArrowUp,
  Bell,
  BookOpen,
  BriefcaseBusiness,
  ChevronDown,
  ChevronRight,
  CircleCheck,
  CircleHelp,
  FileText,
  GitBranch,
  Menu,
  MessageSquareText,
  PanelLeft,
  Plus,
  RotateCcw,
  Search,
  Compass,
  SquarePen,
  UserRound,
  X,
} from "lucide-react";
import { Diagnosis } from "../components/Diagnosis";
import { diagnose } from "../lib/diagnosis.mjs";
import { MyResume } from "../components/MyResume";
import { CareerHome } from "../components/CareerHome";
import { openSession } from "../lib/api.mjs";
import { reviewNotice, worthTelling } from "../lib/home.mjs";
import { Coverage } from "../components/Coverage";
import { alertInfo, freshAlerts, interrupts, newsMessages } from "../lib/alerts.mjs";
import { alertLookups } from "../lib/alert-lookup.mjs";
import { compared, resumeNotes } from "../lib/qualifications.mjs";
import { Result } from "../components/Result";
import { DeepInterview } from "../components/DeepInterview";
import ExperienceCard from "../components/ExperienceCard";
import { uniqueWorks } from "../lib/experience.mjs";
import { addAll, addedNote, checkedNote, githubRequest, previewGithub } from "../lib/github.mjs";
import { ChatAction } from "../components/ChatAction";
import { RoomMenu } from "../components/RoomMenu";
import rooms from "../components/RoomMenu.module.css";
import {
  MAX_CHARS, roadmapRequest, interviewRequest, interviewPosting, interviewReply, menuRequest,
  chatBody, chatRooms, outgoing, replaceWithPosting, savedMessages, withoutRoom, withPosting, withSource,
} from "../lib/chat.mjs";
import { api, user, works, conversation, statuses, approvalBody, submitPosting, gatewayTimeout } from "../lib/api.mjs";

import { Roadmap } from "../components/Roadmap";
import { canShowNews } from "../lib/recommendation-news.mjs";
import { RecommendationNews } from "../components/RecommendationNews";
import { Discovery } from "../components/Discovery";

import { Library, Importer, JobFilters } from "../components/Career";
import { PickedFile } from "../components/FileCard";
import { fileName } from "../lib/resume.mjs";
import { PostingSelect } from "../components/Dropdown";
import { loadFilters, matching, saveFilters } from "../lib/career.mjs";

const modes = {
  chat: ["대화", MessageSquareText, "취업 준비에 관해 무엇이든 물어보세요."],
  job: ["공고 분석", BriefcaseBusiness, "관심 있는 채용 공고 내용을 붙여넣어 주세요."],
  til: ["링크 · 파일", FileText, "가져온 본문이 여기에 표시돼요."],
  github: ["GitHub", GitBranch, "공개 GitHub 저장소·커밋 주소나 프로필 주소(github.com/계정)를 입력하세요."],
};
const sections = {
  roadmap: ["성장 로드맵", GitBranch],
  discover: ["맞춤 공고", Compass],
  jobs: ["공고 찾기", Search],
  saved: ["저장한 공고", BookOpen],
  me: ["내 정보", UserRound],
  review: ["진단하기", FileText],
  job: ["공고 직접 분석", BriefcaseBusiness],
  alerts: ["새 소식", Bell],
  guide: ["사용 가이드", CircleHelp],
  reset: ["기록 초기화", RotateCcw],
};
const groups = [
  ["채용 공고", ["jobs", "discover", "saved", "job"]],
  ["지원 준비", ["review", "roadmap"]],
];
// 창을 열었을 때 무엇을 하는 곳인지 한 줄로 알려 준다
const hints = {
  me: "이력서와 포트폴리오를 한 번만 등록하면 공고 비교, 진단, 심층 면접에서 함께 사용해요.",
  review: "내 정보의 이력서와 포트폴리오를 고른 공고와 맞춰 봐요.",
  jobs: "조건을 고르고 마음에 드는 공고를 누르면, 저장하고 내 경험과 비교해요.",
  saved: "공고를 누르면 비교 결과와 대화를 다시 볼 수 있어요.",
  alerts: "저장한 공고의 결과가 달라지면 여기에 모아 둬요.",
};
const limits = { chat: MAX_CHARS, til: 30000, github: 500 };
// 대화가 고른 행동을 실행할 입력 모드
const actionModes = { analyze_posting: "job", add_portfolio: "til", add_github: "github" };
const failure = "서버에 연결할 수 없습니다. 잠시 후 다시 시도해 주세요.";

function Dialog({ title, close, children }) {
  const ref = useRef(null);
  useEffect(() => {
    const element = ref.current;
    element.showModal();
    return () => element.close();
  }, []);
  return (
    <dialog
      className="careerSheet" ref={ref}
      aria-label={title}
      onCancel={(e) => {
        e.preventDefault();
        close();
      }}
      onClick={(e) => {
        if (e.target === ref.current) close();
      }}
    >
      <div className="sheet">
        <div className="sheetTitle">
          <h2>{title}</h2>
          <button className="icon" aria-label="닫기" onClick={close}>
            <X />
          </button>
        </div>
        {children}
      </div>
    </dialog>
  );
}

const previewOnly = process.env.PROOFIT_PREVIEW_ONLY === "1";

export default function Home() {
  const [browsing, setBrowsing] = useState(false);
  const [picks, setPicks] = useState([]);
  const [alertId, setAlertId] = useState(null);
  const [reviewed, setReviewed] = useState(null); // 홈을 보는 동안 다시 검토를 마친 공고 수
  const onHome = useRef(true);
  const [side, setSide] = useState(false);
  const [mode, setMode] = useState("chat");
  const [drafts, setDrafts] = useState({});
  const text = drafts[mode] || "";
  function setText(value) {
    setDrafts((old) => ({ ...old, [mode]: value }));
  }
  const [panel, setPanel] = useState("");
  const [prefill, setPrefill] = useState({});
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState("");
  const [online, setOnline] = useState(null);
  const [account, setAccount] = useState(null);
  const [posts, setPosts] = useState([]);
  // 채팅 요청으로 방금 만든 면접 버튼. 그 버튼만 처음 그려질 때 면접 창을 연다
  const [startInterview, setStartInterview] = useState(null);
  const [alerts, setAlerts] = useState([]);
  const [items, setItems] = useState([]);
  const [chat, setChat] = useState([]);
  const [room, setRoom] = useState(null); // 지금 대화방의 공고. 없으면 공고 없는 일반 대화(#178)
  const [deleted, setDeleted] = useState([]); // 대화를 지워 사이드바에서 뺀 공고 ID
  const [forgot, setForgot] = useState(null); // 대화 삭제 결과. { failed: 실패 안내 }이거나 성공이면 {}
  const forgotNote = useRef(null);
  const [authors, setAuthors] = useState(null);
  const [retry, setRetry] = useState(false);
  const [selected, change] = useState({});
  const [resumeDraft, setResumeDraft] = useState(null); // 내 정보에서 고치는 중이고 아직 저장하지 않은 이력서
  const [resumeChecks, setResumeChecks] = useState([]); // 저장한 이력서와 공고별 비교 결과
  const savingResume = useRef(false);
  const info = { open: () => open("me"), unsaved: !!resumeDraft };
  const [source, setSource] = useState("link"); // 등록 창에서 받을 것: link 또는 file
  const [filter, setFilter] = useState("");
  const [checking, setChecking] = useState(false);
  const [watching, setWatching] = useState(null); // 새 커밋을 자동 확인 중인 GitHub 계정
  const diagnosisAnchor = useRef(null);
  const stay = useRef(false); // 대화 안의 결과만 바꿀 때는 화면을 옮기지 않는다
  const lastBrowsing = useRef(false);
  const input = useRef(null),
    bottom = useRef(null);
  const pendingPosting = useRef(null);
  const fromDiscovery = useRef(false);
  const runId = useRef(0),
    reading = useRef(0),
    session = useRef(null);
  const told = useRef(new Set()); // 이 화면에서 채팅으로 이미 알린 알림 ID
  const [looked, setLooked] = useState(0); // 알림의 지금 대화 조회가 끝날 때마다 1씩 늘린다
  const lookups = useRef(null);
  lookups.current ??= alertLookups((id) => api(conversation(id)), () => setLooked((n) => n + 1));
  const [finished, setFinished] = useState(null); // 면접 창을 닫은 메시지. 이 뒤로는 소식을 미루지 않는다
  const [news, setNews] = useState(0); // 홈을 보는 동안 대화에 남긴 새 소식 수
  const [comparing, setComparing] = useState(0); // 이력서를 저장할 때마다 1씩 늘려 서류 비교 결과를 기다린다
  const [resumeNews, setResumeNews] = useState([]); // 채팅에 아직 알리지 않은 서류 비교 변화
  const count = alerts.filter((a) => !a.read_at).length;
  const [modeLabel, , placeholder] = modes[mode];

  function append(...messages) {
    setReviewed(null);
    setNews(0);
    setBrowsing(false);
    setChat((old) => [...old, ...messages]);
  }
  // 공고 대화방에서 화면이 바로 답한 말. 저장하지 않지만 대화를 지울 때 함께 빠지게 공고 ID를 단다
  function appendHere(...messages) {
    append(...messages.map((m) => ({ ...m, room: room?.posting_id })));
  }
  function clear() {
    setForgot(null);
    setAccount(null);
    setPicks([]);
    change({});
    saveFilters({});
    setAlertId(null);
    setReviewed(null);
    setBrowsing(false);
    setResumeDraft(null);
    setResumeChecks([]);
    fromDiscovery.current = false;
    pendingPosting.current = null;
    runId.current++;
    reading.current++;
    told.current.clear();
    lookups.current.clear();
    setFinished(null);
    setNews(0);
    setComparing(0);
    setResumeNews([]);
    setChat([]);
    setRoom(null);
    setAlerts([]);
    setPosts([]);
    setDeleted([]);
    setItems([]);
    setChecking(false);
    setRetry(false);
    setDrafts({});
    setMode("chat");
    setPanel("");
    setSide(false);
    setProblem("");
    setAuthors(null);
    setPrefill({});
  }
  async function syncAlerts() {
    const n = ++reading.current;
    try {
      const data = await api(user + "/alerts");
      if (n === reading.current) setAlerts(data);
    } catch (e) {
      if (n !== reading.current) return;
      if (e.status === 401) {
        clear();
        setOnline(false);
      }
      if (e.status !== 404) throw e;
    }
  }
  async function start() {
    setOnline(null);
    setProblem("");
    try {
      session.current ??= openSession();
      setAccount(await session.current);
      // 지운 대화 목록을 읽지 못해도 공고는 보여 준다
      const [saved, gone] = await Promise.all([api(user + "/postings"), api("/me/deleted-chats").catch(() => [])]);
      setPosts(saved);
      setDeleted(gone);
      setOnline(true);
      syncAlerts().catch(() => {});
      const state = await api(works + "/reassess").catch(() => null);
      if (state) {
        setChecking(state.running);
        setRetry(state.failed);
      }
    } catch {
      session.current = null;
      setOnline(false);
    }
  }
  useEffect(() => {
    if (previewOnly) return;
    const channel = typeof BroadcastChannel === "function" ? new BroadcastChannel("proofit-auth") : null;
    if (channel) channel.onmessage = () => window.location.reload();
    function restore(event) {
      if (event.persisted) window.location.reload();
    }
    window.addEventListener("pageshow", restore);
    const login = new URLSearchParams(window.location.search).get("login");
    if (login) {
      window.history.replaceState(null, "", "/");
      if (login === "failed") setPanel("loginFailed");
      if (login === "success" || login === "logout") channel?.postMessage("changed");
    }
    start();
    const timer = setInterval(() => {
      if (!document.hidden) syncAlerts().catch(() => {});
    }, 15000);
    return () => {
      clearInterval(timer);
      channel?.close();
      window.removeEventListener("pageshow", restore);
    };
  }, []);
  // 주기 수집으로 버전이 바뀐 경우에만 마감일과 공고 정보를 갱신한다.
  useEffect(() => {
    const versions = new Map(posts.map(p => [p.posting_id, p.version]));
    if (!alerts.some(a => versions.get(a.posting_id) < a.version)) return;
    let active = true;
    api(user + "/postings").then(fresh => {
      if (!active) return;
      const updates = new Map(fresh.map(p => [p.posting_id, p]));
      if (fresh.some(p => versions.get(p.posting_id) < p.version)) {
        setPosts(old => old.map(p => {
          const next = updates.get(p.posting_id);
          return next?.version > p.version ? next : p;
        }));
      }
    }).catch(() => {}); // 다음 알림 조회 때 재시도
    return () => { active = false; };
  }, [alerts, posts]);
  useEffect(() => {
    if (!checking) return;
    setReviewed(null);
    const n = runId.current;
    let timer;
    let lost = 0;
    async function poll() {
      try {
        const state = await api(works + "/reassess");
        if (n !== runId.current) return;
        if (state.running) {
          timer = setTimeout(poll, 2200);
          return;
        }
        const ids = Object.keys(state.results);
        const results = await Promise.all(ids.map((id) => api(conversation(id))));
        if (n !== runId.current) return;
        setChecking(false);
        setRetry(state.failed);
        if (ids.length) void syncAlerts();
        const messages = results.length
          ? [{ note: "지금 연결된 작업물로 공고를 다시 검토했어요." }, ...results.map((data) => ({ data }))]
          : state.failed ? [] : [{ note: reviewNotice(0) }];
        if (!messages.length) return;
        // 결과가 하나면 이어지는 질문은 그 공고에 관한 것이다
        if (results.length === 1 && !onHome.current) setRoom((old) => old || results[0].posting);
        // 홈을 보고 있으면 채팅으로 옮기지 않고 홈에서 알린다. 결과는 대화에 남겨 두고 사용자가 열게 한다
        if (onHome.current) {
          if (results.length) {
            setBrowsing(true);
            setChat((old) => [...old, ...messages]);
          }
          setReviewed(results.length);
        } else append(...messages);
      } catch (error) {
        if (n !== runId.current) return;
        // Vercel에서는 상태 조회가 남은 재평가를 이어서 돌린다. 함수 시간 한도에 걸린 응답(502~504)은
        // 재평가 실패가 아니므로 몇 번 더 묻는다. 서버는 같은 재평가를 정해진 횟수 넘게 다시 돌리지 않는다.
        if (gatewayTimeout(error) && ++lost < 3) {
          timer = setTimeout(poll, 2200);
          return;
        }
        setChecking(false);
        setRetry(true);
      }
    }
    timer = setTimeout(poll, 800);
    return () => clearTimeout(timer);
  }, [checking]);
  // 공고 정정과 작업물 재평가 소식, 이력서 비교 변화를 채팅에 먼저 남긴다. 홈을 보고 있으면 화면을 옮기지 않고 알려만 준다.
  // 읽음 처리는 하지 않는다. 사용자가 결과를 열 때 읽은 것으로 바뀐다
  useEffect(() => {
    if (!online || busy || interrupts(chat.at(-1), finished)) {
      lookups.current.clear(); // 미루는 동안 판단이 바뀔 수 있어 알릴 때 다시 조회한다
      return;
    }
    // 알림은 당시 판단이라 지금 대화와 비교한다. 모델은 부르지 않는다. 느린 공고를 기다리지 않고 확인이 끝난 공고부터 알린다
    const taken = lookups.current.take(freshAlerts(alerts, told.current, checking));
    // 같은 공고의 더 오래된 소식도 함께 알린 것으로 본다
    for (const { alert } of taken)
      for (const a of alerts) if (a.posting_id === alert.posting_id && a.id <= alert.id) told.current.add(a.id);
    const worth = taken.filter(({ alert, current }) => current && worthTelling(alert, current, chat)).map(({ alert }) => alert);
    const messages = [...newsMessages(worth), ...resumeNews.map(note => ({ note, news: true }))];
    if (!messages.length) return;
    if (resumeNews.length) setResumeNews([]);
    if (onHome.current) {
      setBrowsing(true);
      setNews(old => old + worth.length + resumeNews.length);
    }
    setChat(old => [...old, ...messages]);
  }, [alerts, resumeNews, checking, busy, online, chat, finished, looked]);
  // 이력서를 고치면 서버가 뒤에서 공고별 서류 비교를 다시 한다. 끝난 공고부터 알리며 최대 2분 묻는다
  useEffect(() => {
    if (!comparing) return;
    let active = true;
    let tries = 0;
    let timer;
    const seen = new Set(); // 이번 저장에서 비교 결과를 이미 확인한 공고
    async function poll() {
      let rows = null;
      try {
        rows = await api("/me/resume/checks");
      } catch { /* 다음 차례에 다시 묻는다 */ }
      if (!active) return;
      if (rows) setResumeChecks(rows);
      const notes = resumeNotes(rows || [], seen);
      if (notes.length) setResumeNews(old => [...old, ...notes]);
      if (++tries < 24 && !(rows && compared(rows))) timer = setTimeout(poll, 5000);
    }
    timer = setTimeout(poll, 3000);
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [comparing]);
  useEffect(() => {
    const moved = lastBrowsing.current !== browsing;
    lastBrowsing.current = browsing;
    if (stay.current) stay.current = false;
    else if (chat.at(-1)?.diagnosis) diagnosisAnchor.current?.scrollIntoView({ block: "start" });
    // 진단 결과를 읽는 중에 소식이 뒤에 붙으면 화면을 옮기지 않는다
    else if (!moved && chat.at(-1)?.news && chat.findLast(m => !m.news)?.diagnosis) return;
    else bottom.current?.scrollIntoView({ block: "end" });
  }, [chat, checking, browsing]);

  async function task(label, fn) {
    if (busy || previewOnly) return;
    setBusy(label);
    setProblem("");
    setForgot(null);
    try {
      await fn();
    } catch (e) {
      if (e.status === 401) {
        clear();
        setOnline(false);
      }
      setProblem(e.status ? e.message : failure);
    } finally {
      setBusy("");
    }
  }
  async function loadLibrary() {
    const [list, doc, watch] = await Promise.all([
      api(works),
      api(works + "/portfolio"),
      api(works + "/github/watch").catch(() => null), // 확인하지 못해도 자료 목록은 보여준다
    ]);
    // S08: 같은 근거는 카드 한 장만 보인다
    const cards = uniqueWorks(list);
    setItems(doc ? [doc, ...cards] : cards);
    setWatching(watch?.login || null);
  }
  function stopWatching() {
    return task("자동 확인을 끄는 중", async () => {
      await api(works + "/github/watch", "DELETE");
      setWatching(null);
      append({ note: "GitHub 자동 확인을 껐어요. 이미 연결한 작업물은 그대로예요." });
    });
  }
  // target은 { evidence_id }, { repo }, { account: true } 중 하나다
  function disconnect(target) {
    return task("연결을 해제하는 중", async () => {
      setPicks([]);
      const { withdrawn } = await api(works + "/disconnect", "POST", target);
      append({
        note: withdrawn.length
          ? `작업물 연결을 해제하고, 이 작업물을 쓴 공고 ${withdrawn.length}개의 결과를 거뒀어요.`
          : "작업물 연결을 해제했어요.",
      });
      setRetry(false);
      setChecking(true);
      await loadLibrary();
      // 대화에 남은 이전 결과에서 승인 버튼과 해제한 원문을 없앤다
      const fresh = await Promise.all(withdrawn.map((id) => api(conversation(id))));
      const latest = new Map(fresh.map((data) => [data.posting?.posting_id, data]));
      setChat((old) => old.map((m) => (latest.has(m.data?.posting?.posting_id)
        ? { ...m, data: latest.get(m.data.posting.posting_id) } : m)));
    });
  }
  function choose(id) {
    const key = ["link", "file"].includes(id) ? "til" : id;
    if (key === "til") {
      setSource(id);
      setDrafts(old => ({...old, til: ""}));
    }
    if (panel !== "me") fromDiscovery.current = false;
    setPrefill({});
    setMode(key);
    setPanel("entry");
    setSide(false);
    setProblem("");
    setAuthors(null);
    input.current?.focus();
  }
  function home() {
    fromDiscovery.current = false;
    pendingPosting.current = null;
    setNews(0);
    setReviewed(null); // 대화를 비우거나 바꾸면 "결과 보기"가 가리킬 결과가 없다
    setBrowsing(false);
    setChat([]);
    setRoom(null);
    setDrafts({});
    setSide(false);
    setPanel("");
    setMode("chat");
    setPrefill({});
    setProblem("");
    input.current?.focus();
  }
  function showRoadmap(question, at) {
    setSide(false);
    setPanel("");
    setReviewed(null);
    setNews(0);
    setBrowsing(false);
    setChat(old => [...old.filter(m => !m.roadmap), { mine: question, room: at }, { roadmap: true }]);
  }
  function open(key) {
    fromDiscovery.current = false;
    if (key === "roadmap") return showRoadmap("저장한 공고로 성장 로드맵 보여줘");
    if (key === "job") return choose("job");
    change(key === "jobs" ? loadFilters() : {});
    setItems([]);
    setFilter("");
    setProblem("");
    setPanel(key);
    setSide(false);
    if (key === "alerts") task("알림 확인 중", syncAlerts);
    if (["saved", "review"].includes(key)) task("공고 확인 중", async () => setPosts(await api(user + "/postings")));
    if (key === "jobs") task("공고를 불러오는 중", async () => setItems(await api(user + "/greenhouse")));
    if (key === "me")
      task("작업물 확인 중", loadLibrary);
  }
  // 저장된 대화를 읽지 못해도(null) 공고와 판단은 보여 준다
  async function savedChat(id) {
    try {
      return await api(conversation(id) + "/messages");
    } catch (error) {
      if (error.status === 401) throw error;
      return null;
    }
  }
  // keep: 로드맵과 만든 계획이 남도록 대화를 지우지 않고 공고를 덧붙인다
  async function view(id, alertId, keep) {
    // 다른 공고로 바꿀 때는 그 공고의 저장된 대화도 이어서 보여 준다
    const [data, history] = await Promise.all([
      api(conversation(id)),
      keep && room?.posting_id === id ? undefined : savedChat(id),
    ]);
    if (alertId) {
      await api(user + "/alerts/" + alertId + "/read", "PUT");
      await syncAlerts();
    }
    // 덧붙일 때 목록이 그대로면 바꾸지 않는다. 바꾸면 로드맵을 다시 불러온다
    setPosts((old) => keep && old.some((p) => p.posting_id === id && p.version === data.posting.version)
      ? old : [data.posting, ...old.filter((p) => p.posting_id !== id)]);
    setPanel("");
    setSide(false);
    setReviewed(null);
    setNews(0);
    setBrowsing(false);
    setChat((old) => (keep ? withPosting(old, data, history) : replaceWithPosting(old, data, news > 0, history)));
    setRoom(data.posting);
  }
  function selectPosting(item, keep, recommended = false) {
    task("공고를 확인하고 있어요.", async () => {
      if ((recommended || ["jobs", "discover"].includes(panel)) && !item.saved) {
        await api(user + "/greenhouse/" + encodeURIComponent(item.posting_id), "PUT");
        setPosts(await api(user + "/postings"));
      }
      await view(item.posting_id, panel === "alerts" && !item.read_at ? item.id : null, keep);
    });
  }
  // 저장된 대화를 지우고 사이드바에서 뺀다. 공고와 판단은 남아 저장한 공고에서 다시 열 수 있다
  function forgetRoom(posting) {
    if (!window.confirm(`${posting.company} · ${posting.position} 공고에서 나눈 대화를 삭제할까요?\n공고와 분석 결과는 저장한 공고에 남아요. 삭제한 대화는 되돌릴 수 없어요.`)) return;
    task("대화를 삭제하고 있어요.", async () => {
      try {
        await api(conversation(posting.posting_id) + "/messages", "DELETE");
      } catch (error) {
        if (error.status === 401) throw error;
        // 휴대폰에서는 사이드바가 본문의 오류를 가리므로 목록 옆에서 알린다
        return setForgot({ failed: "대화를 삭제하지 못했어요. " + (error.status ? error.message : failure) });
      }
      setChat((old) => withoutRoom(old, posting.posting_id));
      if (room?.posting_id === posting.posting_id) setRoom(null); // 지운 방에 이어서 말하지 않는다
      setDeleted((old) => [...old, posting.posting_id]);
      setForgot({});
    });
  }
  function interviewNote(posting, note) {
    const id = Date.now();
    if (online && !previewOnly) setStartInterview(id);
    return { note, interview: posting, workInterview: !posting, id };
  }
  function interviewOn(id) {
    task("공고를 확인하고 있어요.", async () => {
      // 저장 목록의 공고가 정정됐을 수 있어 최신 버전으로 면접을 연다
      const { posting } = await api(conversation(id));
      setPosts((old) => [posting, ...old.filter((p) => p.posting_id !== id)]);
      appendHere(interviewNote(posting, posting.company + " · " + posting.position + " 공고로 AI 심층 면접을 시작해요."));
    });
  }
  function send() {
    if (!text.trim()) {
      input.current?.focus();
      return;
    }
    setProblem("");
    if (mode === "chat") {
      const value = text.trim();
      if (roadmapRequest(value)) {
        setText("");
        showRoadmap(value, room?.posting_id);
        return;
      }
      const reply = interviewReply(chat.at(-1), value);
      if (reply) {
        setText("");
        appendHere({ mine: value }, reply === "works"
          ? interviewNote(null, "내 정보로 면접을 연습해요. 준비되면 면접 시작을 눌러 주세요.")
          : { note: "알겠어요. 면접 연습은 나중에 다시 요청해 주세요." });
        return;
      }
      if (interviewRequest(value)) {
        const posting = interviewPosting(chat, value);
        if (posting) {
          setText("");
          appendHere({ mine: value }, interviewNote(posting, posting.company + " · " + posting.position + " 공고로 AI 심층 면접을 시작해요."));
          return;
        }
        task("면접에 쓸 자료를 확인하고 있어요.", async () => {
          const { available } = await api("/interview/works/options");
          setText("");
          appendHere({ mine: value }, {
            note: posts.length ? (available ? "저장한 공고나 내 정보 중 어떤 자료로 면접을 연습할까요?" : "면접을 연습할 공고를 골라 주세요.") : available
              ? "내 정보에 등록한 자료로 면접을 연습할까요? ‘네’라고 답하거나 아래 버튼을 눌러 주세요."
              : "면접에 쓸 공고를 찾거나 내 정보에서 이력서나 포트폴리오를 등록해 주세요.",
            choose: true, practice: available, offeredPractice: available && !posts.length,
            jump: posts.length ? null : "jobs",
          });
        });
        return;
      }
      const jump = menuRequest(value);
      if (jump) {
        setText("");
        appendHere({ mine: value }, { note: jump === "review"
          ? "진단할 공고를 골라 주세요. 내 정보의 이력서와 포트폴리오를 함께 봐요."
          : "아래에서 " + sections[jump][0] + " 화면을 열 수 있어요.", jump });
        return;
      }
      // 홈 입력창은 공고를 가리키지 않는다. 공고 대화방을 떠나 공고 없는 새 대화로 시작한다
      const leaving = dashboard && room;
      const at = leaving ? null : room;
      const messages = outgoing(leaving ? [] : chat, value, at);
      task("답을 준비하고 있어요.", async () => {
        // 답을 받은 뒤에만 대화에 남기고 입력창을 비운다. 실패하면 입력이 그대로 남아 다시 보낼 수 있다
        const result = await api("/chat", "POST", chatBody(messages, at));
        setText("");
        if (at) setDeleted((old) => old.filter((id) => id !== at.posting_id)); // 다시 대화하면 목록에 돌아온다
        if (leaving) {
          setRoom(null);
          setChat((old) => old.filter((m) => news > 0 && m.news)); // 아직 보지 않은 소식은 남긴다
        }
        append({ mine: value, say: messages.at(-1), room: at?.posting_id });
        append({
          note: result.reply,
          say: { role: "assistant", content: result.reply },
          room: at?.posting_id,
          action: withSource(result.action, messages),
        });
      });
      return;
    }
    if (mode === "github") {
      task("GitHub 작업물을 확인하고 있어요.", async () => {
        setAuthors(await previewGithub(api, works, text));
        setPanel("submit");
      });
    } else setPanel("submit");
  }
  // 대화가 고른 행동은 기존 양식을 채워 열기만 한다. 저장과 분석은 사용자가 양식에서 확인해야 실행된다.
  function run(action) {
    setProblem("");
    if (action.type === "find_postings") {
      open("jobs");
      setFilter(action.query || "");
      return;
    }
    if (action.type === "check_github") {
      // 입력할 것이 없어 바로 확인한다. 새 커밋이 들어가면 저장한 공고를 다시 검토한다
      task("GitHub에서 새 작업을 확인하고 있어요.", async () => {
        const result = await api(works + "/github/check", "POST");
        append({ note: checkedNote(result), workAdded: result.added > 0 });
        if (result.reassessing) {
          setRetry(false);
          setChecking(true);
        }
      });
      return;
    }
    if (action.type === "add_til") return open("me");
    const key = actionModes[action.type];
    const value = key === "github" ? action.url : action.source;
    if (!value) return;
    if (value.length > (limits[key] ?? Infinity)) {
      setProblem("내용이 너무 길어요. 입력 모드를 바꿔 나눠서 등록해 주세요.");
      return;
    }
    const show = () => {
      setMode(key);
      // 그 모드에 쓰던 초안은 양식을 닫을 때 되돌린다
      setPrefill({ company: action.company, position: action.position, title: action.title,
        fromChat: true, draft: drafts[key] });
      setDrafts((old) => ({ ...old, [key]: value }));
      setPanel("submit");
    };
    if (key === "github")
      task("GitHub 작업물을 확인하고 있어요.", async () => {
        setAuthors(await previewGithub(api, works, value));
        show();
      });
    else show();
  }
  function submit(event) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    task(mode === "job" ? "공고와 내 경험을 대조하고 있어요." : "작업물을 저장하고 있어요.", async () => {
      const value = text.trim();
      if (mode === "job") {
        const company = fields.get("company").trim(),
          position = fields.get("position").trim();
        const data = await submitPosting(pendingPosting, { company, position, raw_text: value });
        setReviewed(null);
        setNews(0);
        setBrowsing(false);
        // 다른 공고의 대화방에서 분석했으면 새 공고의 대화방으로 옮긴다
        const entered = room?.posting_id !== data.posting.posting_id;
        const moved = room && entered;
        // 같은 원문을 이미 분석했으면 그 공고의 저장된 대화를 이어서 보여 준다
        const history = entered ? await savedChat(data.posting.posting_id) : [];
        setRoom(data.posting);
        setChat((old) => [
          ...old.filter((m) => !moved && m.data?.posting?.posting_id !== data.posting.posting_id),
          { mine: company + " · " + position + " 공고를 분석해 주세요." },
          { data },
          ...savedMessages(history, data.posting.posting_id),
        ]);
        setPosts((old) => [data.posting, ...old.filter((p) => p.posting_id !== data.posting.posting_id)]);
      } else {
        const github = mode === "github" && githubRequest(authors, value, fields);
        if (mode === "github" && !github) {
          setProblem(authors.profile ? "가져올 저장소를 선택해 주세요." : "본인 작성자를 선택해 주세요.");
          return;
        }
        const payload = github ? github.body : { title: fields.get("title").trim(), text: value };
        // GitHub는 30개씩 들어가서, 남은 커밋이 없을 때까지 화면이 이어서 보낸다
        const result = github
          ? await addAll((path, body) => api(works + path, "POST", body), github, (n, left) =>
              setBusy("작업물을 가져오고 있어요. " + n + "건 추가, 남은 커밋 " + left + "건"))
          : await api(works + "/" + mode, "POST", payload);
        append({ mine: modeLabel + " · " + (github ? github.label : payload.title) });
        append({ note: addedNote(result), workAdded: result.evidence_ids.length > 0 });
        if (result.error) setProblem(result.error.status ? result.error.message : failure);
        if (result.reassessing) {
          setRetry(false);
          setChecking(true);
        }
      }
      setPicks([]);
      setPanel(mode === "til" && fromDiscovery.current ? "discover" : "");
      fromDiscovery.current = false;
      setText("");
      setMode("chat");
      setAuthors(null);
      setPrefill({});
    });
  }
  function answer(data, approve) {
    task("승인 상태를 확인하고 있어요.", async () => {
      const path = conversation(data.posting.posting_id);
      let result;
      try {
        result = await api(path + "/approval", "POST", approvalBody(data.approval, approve));
      } catch (e) {
        if (e.status === 409) await view(data.posting.posting_id, null, chat.some((m) => m.roadmap));
        throw e;
      }
      setChat((old) =>
        old.map((m) =>
          m.data?.approval?.approval_id === result.approval_id
            ? { data: { ...m.data, approval: result } }
            : m,
        ),
      );
      append({ approved: result.status === "approved", note: statuses[result.status] || "최신 공고를 확인해 주세요." });
    });
  }
  function close() {
    if (!busy && !savingResume.current) {
      if (panel === "submit" && prefill.fromChat) {
        setDrafts((old) => ({ ...old, [mode]: prefill.draft || "" }));
        setAuthors(null);
      }
      setPrefill({});
      setMode("chat");
      setPanel("");
      setProblem("");
    }
  }
  const tip = problem && (
    <p role="alert" className="error">
      {problem}
    </p>
  );
  const pending = busy && (
    <p role="status" className="pending">
      {busy}
    </p>
  );
  const list = panel === "alerts" ? alerts : panel === "saved" ? posts : items;
  const visible = matching(list, filter, selected);
  // 버튼 하나로 내 정보의 이력서와 포트폴리오를 함께 진단한다
  function unsavedResume() {
    if (!resumeDraft) return false;
    append({ note: "저장하지 않은 이력서가 있어요. 내 정보에서 저장하거나 수정을 취소한 뒤 다시 진단해 주세요.", jump: "me" });
    setPanel("");
    return true;
  }
  function startDiagnosis(posting) {
    if (unsavedResume()) return;
    const current = runId.current;
    task("내 정보를 읽고 공고와 맞춰 보고 있어요. 조금 걸려요.", async () => {
      const result = await diagnose(api, posting);
      if (current !== runId.current) return;
      append({ mine: `${posting.company} · ${posting.position} 공고로 진단해 주세요.` }, result.resume || result.portfolio
        ? { diagnosis: result }
        : { note: "내 정보가 아직 비어 있어요. 이력서나 포트폴리오를 등록하면 진단할 수 있어요.", jump: "me" });
      setRoom(posting); // 목록에서 다른 공고를 골랐어도 이어지는 질문은 진단한 공고에 관한 것이다
      setPanel("");
    });
  }
  // 끝내지 못한 쪽만 다시 진단해 같은 결과 안에서 바꾼다
  function retryDiagnosis(message, only) {
    if (only === "resume" && unsavedResume()) return;
    const current = runId.current;
    task("다시 진단하고 있어요. 조금 걸려요.", async () => {
      const result = await diagnose(api, message.diagnosis.posting, only);
      if (current !== runId.current) return;
      stay.current = true;
      setChat(old => old.map(m => m === message ? { ...m, diagnosis: { ...m.diagnosis, ...result } } : m));
    });
  }

  const dashboard = !chat.length || browsing;
  onHome.current = dashboard;
  const selectedAlert = alerts.find(a => a.id === alertId);
  const blocked = !!busy || !online || previewOnly;
  function goHome() {
    setBrowsing(true);
    setSide(false);
    document.querySelector(".shell main")?.scrollTo(0, 0);
  }
  function focusChat() {
    // 홈을 보는 동안 공고 하나를 다시 검토했으면 그 공고의 대화로 이어 간다
    if (reviewed === 1) setRoom((old) => old || chat.findLast((m) => m.data?.posting)?.data.posting || null);
    setReviewed(null);
    setNews(0);
    setBrowsing(false);
    setSide(false);
    input.current?.focus();
  }
  function inspect(alert) {
    setAlertId(alert.id);
    open("changes");
  }
  function openUpdate(item, keep) {
    if (!item.id) return selectPosting(item);
    return task("공고를 확인하고 있어요.", () => view(item.posting_id, item.read_at ? null : item.id, keep));
  }
  useEffect(() => { forgotNote.current?.scrollIntoView({ block: "nearest" }); }, [forgot]);
  const recent = chatRooms(posts, deleted);
  const nav = (key) => {
    const [name, Icon] = sections[key];
    return (
      <button key={key} disabled={!!busy || (previewOnly && key !== "guide")} onClick={() => open(key)}>
        <Icon />
        {name}
      </button>
    );
  };
  return (
    <div className={"shell" + (side ? " switched" : "")}>
      {side && <button className="scrim" aria-label="메뉴 닫기" onClick={() => setSide(false)} />}
      <aside>
        <div className="brand">
          <img alt="" src="/icon.svg" width="34" height="34" />
          Proofit
          <button className="icon" aria-label="사이드바 접기" onClick={() => setSide(!side)}>
            <PanelLeft />
          </button>
        </div>
        <button className="homeNav" aria-current={dashboard ? "page" : undefined} onClick={goHome} disabled={!!busy}><House/> 홈</button>
        {browsing && !!chat.length && <button className="homeNav" onClick={focusChat}><MessageSquareText/> 대화 이어보기</button>}
        <button className="new" onClick={home} disabled={!!busy}>
          <SquarePen />새 대화
          <Plus />
        </button>
        <button className="homeNav" onClick={() => open("me")} disabled={!!busy || previewOnly}><UserRound/> 내 정보</button>
        <nav className="careerNav">{groups.map(([label, keys]) =>
          <details open key={label}>
            <summary>{label}<ChevronDown size={15} /></summary>
            {keys.map(nav)}
          </details>)}</nav>
        <div className="recent">
          <small>공고별 대화</small>
          {forgot && <p ref={forgotNote} role={forgot.failed ? "alert" : "status"} className={rooms.note + (forgot.failed ? " error" : "")}>
            {forgot.failed || "대화를 삭제했어요. 공고는 저장한 공고에 있어요."}</p>}
          {recent.length ? (
            recent.map((p) => (
              <div className={rooms.row} key={p.posting_id}>
                <button disabled={!!busy} onClick={() => selectPosting(p)}
                  aria-current={!dashboard && room?.posting_id === p.posting_id ? "true" : undefined}>
                  <MessageSquareText />
                  <span>
                    {p.company} · {p.position}
                  </span>
                </button>
                <RoomMenu title={p.company + " · " + p.position} disabled={blocked} onDelete={() => forgetRoom(p)} />
              </div>
            ))
          ) : (
            <p>
              공고를 분석하면 여기에
              <br />
              대화가 저장돼요.
            </p>
          )}
        </div>
        <nav className="bottom">
          {nav("guide")}
          {!account?.label && nav("reset")}
        </nav>
        <div className="profile">
          <span>
            <UserRound />
          </span>
          <div>
            {account?.label || "게스트"}<small>{account?.label ? "내 계정" : "이 브라우저에서만 저장"}</small>
          </div>
        </div>
      </aside>
      <main>
        <header>
          <button className="icon toggle" aria-label="메뉴 열기" onClick={() => setSide(!side)}>
            <Menu />
          </button>
          <div className="mainTitle">
            <span>Proofit</span> {dashboard ? "홈" : room ? room.company + " · " + room.position : "커리어 코치"}
          </div>
          <button className="account" disabled={!!busy} onClick={() => open("account")}>
            {account?.label ? "내 계정" : "로그인"}
          </button>
          <button
            className="icon bell"
            onClick={() => open("alerts")}
            disabled={!!busy || previewOnly}
            aria-label={"새 소식 " + count + "건"}
          >
            <Bell />
            {count > 0 && <b>{count}</b>}
          </button>
        </header>
        <div className={dashboard ? "stage landing" : "stage active"}>
          {dashboard && <CareerHome posts={posts} alerts={alerts} picks={picks}
            open={open} select={item => openUpdate(item)} inspect={inspect} disabled={blocked} preview={previewOnly} online={online} checking={checking} />}
          {!!chat.length && (
            <div className="thread" hidden={dashboard} aria-live="polite">
              {chat.map((m, i) =>
                m.diagnosis ? (
                  <Diagnosis key={i} value={m.diagnosis} disabled={blocked} openInfo={() => open("me")}
                    retry={(only) => retryDiagnosis(m, only)} anchor={i === chat.length - 1 ? diagnosisAnchor : undefined} />
                ) : m.roadmap ? (
                  <Roadmap key="roadmap" checking={checking} posts={posts} disabled={!online || !!busy || previewOnly}
                    onSource={(source) => selectPosting(source, true)} onAdd={() => open("me")} onJobs={() => open("jobs")} />
                ) : m.data ? (
                  <Fragment key={i}>
                    <Result data={m.data} online={!!online && !previewOnly} busy={!!busy} onAnswer={(yes) => answer(m.data, yes)}
                      info={info} />
                    {m.data.posting && (
                      <div className="diagnose">
                        <button className="primary" disabled={blocked} onClick={() => startDiagnosis(m.data.posting)}>진단하기</button>
                        <small>내 정보의 이력서와 포트폴리오를 이 공고와 맞춰 봐요.</small>
                      </div>
                    )}
                  </Fragment>
                ) : (
                  <Fragment key={i}>
                    <div className={(m.mine ? "mine" : "note") + (m.say || m.note?.includes("\n") ? " said" : "")}>
                      {m.approved && <CircleCheck className="approvedMark" aria-hidden="true"/>}{m.mine || m.note}
                    </div>
                    {m.alert && <div className="interviewChoices">
                      <button className="plain" disabled={blocked} onClick={() => openUpdate(m.alert, true)}>최신 결과 보기</button>
                    </div>}
                    {m.jump && <button className="plain" disabled={!!busy} onClick={() => open(m.jump)}>{sections[m.jump][0]} 열기</button>}
                    {(m.interview || m.workInterview) && <DeepInterview key={m.id} posting={m.interview} start={m.id === startInterview} info={info}
                      onOpen={(open) => setFinished(open ? null : m)} disabled={!online || previewOnly || !!busy} />}
                    {m.choose && <div className="interviewChoices">
                      {m.practice ? <DeepInterview info={info} onOpen={(open) => setFinished(open ? null : m)} disabled={!online || previewOnly || !!busy} />
                        : <button className="plain" disabled={!!busy} onClick={() => open("me")}>내 정보 열기</button>}
                      {posts.length > 0 && <PostingPicker label="면접을 연습할 공고" action="면접 시작" posts={posts} disabled={!online || !!busy} start={interviewOn} />}
                    </div>}
                    {m.action && <ChatAction action={m.action} busy={!!busy} onRun={() => run(m.action)} />}
                  </Fragment>
                ),
              )}
              {checking && <p className="pending">추가한 작업물로 보완이 필요한 공고를 다시 검토하고 있어요.</p>}
              <div ref={bottom} />
            </div>
          )}
          <div className="composeWrap">
            {!blocked && !panel && !checking && canShowNews(dashboard, chat.at(-1)) &&
              <RecommendationNews Dialog={Dialog} posts={posts} setPosts={setPosts} save={job => selectPosting(job, true, true)}
                forget={id => setPicks(old => old.filter(p => p.posting_id !== id))} />}
            {dashboard && checking && <p className="pending" role="status">새 작업물로 공고를 다시 검토하고 있어요.</p>}
            {dashboard && !checking && reviewed !== null && <p className="pending reviewed" role="status">{reviewNotice(reviewed)}
              {reviewed > 0 && <button className="plain" disabled={!!busy} onClick={focusChat}>결과 보기</button>}</p>}
            {dashboard && news > 0 && <p className="pending reviewed" role="status">새 소식 {news}건을 대화에 남겼어요.
              <button className="plain" disabled={!!busy} onClick={focusChat}>대화 보기</button></p>}
            {!panel && (
              <>
                {pending}
                {tip}
              </>
            )}
            {online === false && (
              <p className="error">
                세션에 연결하지 못했어요.{" "}
                <button
                  onClick={() => {
                    session.current = null;
                    start();
                  }}
                >
                  다시 연결
                </button>
              </p>
            )}
            {retry && (
              <p className="pending" role="status">
                바꾼 작업물은 저장했지만 공고를 다시 검토하지 못했어요. 잠시 후 아래 버튼을 눌러 주세요.
              </p>
            )}
            {retry && (
              <button
                className="plain"
                onClick={() =>
                  task("다시 검토를 요청하는 중", async () => {
                    await api(works + "/reassess", "POST");
                    setRetry(false);
                    setChecking(true);
                  })
                }
              >
                다시 검토하기
              </button>
            )}
            <div className="composer">
              <textarea
                ref={input}
                aria-label="대화"
                placeholder={room && !dashboard ? room.company + " 공고에 관해 물어보세요." : modes.chat[2]}
                value={drafts.chat || ""}
                maxLength={limits.chat}
                disabled={!!busy}
                onChange={(e) => setDrafts(old => ({ ...old, chat: e.target.value }))}
                onKeyDown={(e) => {
                  if (e.key !== "Enter" || e.nativeEvent.isComposing || !online) return;
                  if (e.ctrlKey || e.metaKey || (mode === "chat" && !e.shiftKey)) {
                    e.preventDefault();
                    send();
                  }
                }}
              />
              <div className="tools">
                <button className="send" disabled={!online || !!busy} onClick={send} aria-label="입력 보내기">
                  <ArrowUp />
                </button>
              </div>
            </div>
          </div>
        </div>
        <footer>Proofit은 지원 준비를 도와드려요. 실제 지원은 직접 진행해 주세요.</footer>
        <nav className="mobileNav" aria-label="주요 메뉴">
          <button disabled={!!busy} aria-current={dashboard ? "page" : undefined} onClick={goHome}><House/>홈</button>
          <button disabled={blocked} onClick={() => open("jobs")}><Compass/>공고</button>
          <button disabled={blocked} aria-current={!dashboard ? "page" : undefined} onClick={focusChat}><MessageSquareText/>AI 채팅</button>
          <button disabled={blocked} onClick={() => open("me")}><UserRound/>내 정보</button>
          <button disabled={blocked} onClick={() => open("alerts")}><Bell/>소식 {count || ""}</button>
        </nav>
      </main>
      {panel && (
        <Dialog
          title={
            (panel === "account" || panel === "loginFailed" ? (account?.label ? "내 계정" : "Proofit 로그인") : null) ||
            (panel === "changes" && "변경 근거") || sections[panel]?.[0] ||
            modeLabel
          }
          close={close}
        >
          {panel === "changes" && (selectedAlert ? <>
            <h3>{selectedAlert.company} · {selectedAlert.position}</h3>
            <AlertChanges alert={selectedAlert}/>
            <button className="primary" disabled={blocked} onClick={() => openUpdate(selectedAlert)}>최신 공고와 판단 확인</button>
          </> : <p>새 소식에서 최신 내용을 확인해 주세요.</p>)}
          {(panel === "account" || panel === "loginFailed") && (
            <div className="accountSheet">
              {panel === "loginFailed" && <p role="alert">로그인을 완료하지 못했어요. 같은 브라우저에서 다시 시도해 주세요.</p>}
              {account?.label ? (
                <>
                  <strong>{account.label}</strong>
                  <p>로그아웃해도 계정에 저장한 공고와 작업물은 유지돼요. 이 브라우저의 게스트 기록으로 돌아갑니다.</p>
                  <button className="primary" disabled={!!busy} onClick={() => task("로그아웃 중", async () => {
                    await api("/auth/logout", "POST");
                    saveFilters({});
                    window.location.replace("/?login=logout");
                  })}>이 기기에서 로그아웃</button>
                </>
              ) : (
                <>
                  <p>저장한 공고와 작업물을 다른 기기에서도 이어서 확인하세요. 처음 로그인하면 계정이 만들어져요.</p>
                  <button className="primary" disabled={!account?.enabled || !!busy}
                    onClick={() => task("Google로 이동 중", async () => {
                      const { url } = await api("/auth/google", "POST");
                      window.location.assign(url);
                    })}>Google로 계속하기</button>
                  {!account?.enabled && <small>지금은 게스트로만 이용할 수 있어요.</small>}
                  <button className="plain" onClick={close}>게스트로 계속하기</button>
                  <small>게스트 기록은 계정에 합쳐지지 않아요. 이동하면 작성 중인 초안은 사라집니다.</small>
                </>
              )}
            </div>
          )}
          {panel === "entry" && <>
            {mode === "til" && prefill.file ? <>
              <PickedFile name={prefill.file} text={text} warning={prefill.warning} />
              <div className="row" style={{ marginBottom: 12 }}><button type="button" className="plain" disabled={!!busy} onClick={() => { setText(""); setPrefill({}); }}>다른 파일로 바꾸기</button></div>
            </> : mode === "til" &&
              <Importer key={source} only={source} limit={limits[mode]} disabled={!!busy}
                onRead={(body, name, warning) => {
                  setText(body);
                  if (source === "file") setPrefill({ title: fileName(name), file: fileName(name), warning });
                  else setPrefill({ title: (name.startsWith("https://") ? new URL(name).hostname : name).slice(0, 200) });
                }} />}
            {mode === "github" ?
              <input aria-label="GitHub 주소" placeholder={placeholder} value={text} onChange={e => setText(e.target.value)} maxLength={500} /> :
              !(mode === "til" && source === "file") && <textarea aria-label={modeLabel} value={text} onChange={e => setText(e.target.value)}
                readOnly={mode === "til"} placeholder={placeholder} maxLength={limits[mode]} />}
            {!(mode === "til" && source === "file") && <p>{text.length.toLocaleString()}{limits[mode] && " / " + limits[mode].toLocaleString()}자</p>}
            <button className="primary" disabled={!!busy || !text.trim()} onClick={send}>내용 확인하기</button>
          </>}
          {panel === "submit" && (
            <form onSubmit={submit}>
              {mode === "job" ? (
                <>
                  <label>
                    기업명
                    <input name="company" required pattern=".*\S.*" placeholder="예) 프루핏" defaultValue={prefill.company} />
                  </label>
                  <label>
                    직무명
                    <input name="position" required pattern=".*\S.*" placeholder="예) 콘텐츠 마케터" defaultValue={prefill.position} />
                  </label>
                </>
              ) : mode === "github" && authors.profile ? (
                <>
                  <p>@{authors.profile.login} 계정이 최근 1년간 커밋한 공개 저장소예요. 가져올 저장소를 선택하세요.</p>
                  {authors.profile.repos.map((r) => (
                    <label className="author" key={r.repo}>
                      <input type="checkbox" name="repos" value={r.repo} defaultChecked />
                      {r.repo} · {r.commits}건
                    </label>
                  ))}
                  {!authors.profile.repos.length && <p>최근 1년간 커밋한 공개 저장소가 없어요.</p>}
                  <p>
                    이 계정으로 작성한 커밋만 가져와요. 커밋 수는 GitHub 기여 기록 기준이라 병합 커밋도 세지만, 병합 커밋은
                    직접 한 작업이 아니라서 가져오지 않아요. 계정에 연결되지 않은 이메일로 남긴 커밋도 빠지니, 그런 커밋은
                    저장소 주소로 넣고 작성자를 골라 주세요.
                  </p>
                </>
              ) : mode === "github" ? (
                <>
                  <p>본인이 작성한 커밋의 작성자만 선택하세요.</p>
                  {authors.authors.map((a) => (
                    <label className="author" key={a.author_id}>
                      <input type="checkbox" name="authors" value={a.author_id} />
                      {a.label} · {a.commits}건<small>{a.author_id}</small>
                    </label>
                  ))}
                  {authors.more && (
                    <p>일부 작성자만 표시돼요. 찾는 사람이 없으면 커밋 주소로 시도해 주세요.</p>
                  )}
                </>
              ) : (
                <>
                  <label>
                    제목
                    <input
                      name="title"
                      required
                      pattern=".*\S.*"
                      placeholder="예) 콘텐츠 마케팅 포트폴리오"
                      maxLength={200}
                      defaultValue={prefill.title}
                    />
                  </label>
                  <p>
                    본인 자료만 등록하세요. 링크와 파일의 내용은 본인 진술로 표시돼요. 추가하면 보완이 필요한 공고를 다시 검토하고,
                    공고별 포트폴리오 순서와 추천에도 사용해요.
                  </p>
                </>
              )}
              {mode === "til" && prefill.file ? <PickedFile name={prefill.file} text={text} warning={prefill.warning} /> : <p className="preview">{text}</p>}
              <button disabled={!!busy} className="primary">
                {mode === "job" ? "공고 분석하기" : mode === "github" ? (authors?.profile ? "선택한 저장소에서 커밋 추가" : "선택한 커밋 추가") : "저장하기"}
              </button>
            </form>
          )}
          {panel === "discover" && (
            <Discovery onResults={setPicks} busy={!!busy} save={selectPosting} portfolio={() => { open("me"); fromDiscovery.current = true; }} browse={() => open("jobs")} />
          )}
          {panel === "guide" && (
            <>
              <p>Proofit은 채용 공고와 내 경험을 비교해서 지금 지원할 만한지, 무엇을 더 채우면 되는지 알려줘요.</p>
              <ol>
                <li><strong>공고 고르기</strong><br />공고 찾기에서 조건을 고르고 마음에 드는 공고를 누르세요. 가지고 있는 공고는 공고 직접 분석에 붙여넣으면 돼요.</li>
                <li><strong>내 정보 등록</strong><br />내 정보에 이력서와 포트폴리오(GitHub, 링크, 파일)를 등록하세요. 작업물을 추가할 때마다 근거가 부족했던 공고를 다시 비교해요.</li>
                <li><strong>결과 보고 준비하기</strong><br />맞는 요건과 부족한 요건을 확인하고, 진단하기와 심층 면접으로 이어가세요. 등록한 이력서와 포트폴리오를 그대로 사용해요.</li>
              </ol>
              <p>궁금한 점은 대화창에 물어보면 돼요. 제안 문장은 직접 승인해야 저장되고, 기업에는 보내지 않아요.</p>
              <p>개인정보와 비밀 키는 입력하지 마세요. 게스트 기록은 이 브라우저에서만 이어집니다.</p>
            </>
          )}
          {panel === "reset" && (
            <>
              <p>
                이 브라우저의 게스트 공고, 대화, 작업물, 알림, 승인한 문장을 모두 삭제합니다. 되돌릴 수 없어요.
              </p>
              <button
                disabled={!!busy}
                className="primary danger"
                onClick={() =>
                  task("초기화하는 중", async () => {
                    await api("/session", "DELETE");
                    clear();
                    session.current = null;
                    await start();
                  })
                }
              >
                모두 삭제하고 새로 시작
              </button>
            </>
          )}
          {hints[panel] && <p>{hints[panel]}</p>}
          {panel === "review" && (posts.length ? <PostingPicker label="지원할 공고" action="진단하기" posts={posts} disabled={blocked}
            start={id => startDiagnosis(posts.find(p => p.posting_id === id))} /> : !busy && <>
            <p className="empty">아직 저장한 공고가 없어요. 먼저 공고를 골라 주세요.</p>
            <button className="primary" onClick={() => open("jobs")}>공고 찾기</button>
          </>)}
          {panel === "me" && <MyResume draft={resumeDraft} setDraft={setResumeDraft} rows={resumeChecks} setRows={setResumeChecks}
            saving={savingResume} disabled={!!busy}
            onSaved={() => setComparing(n => n + 1)} />}
          {panel === "me" && <Library choose={choose} items={items} busy={!!busy}
            login={watching} disconnect={disconnect} stopWatching={stopWatching} />}
          {panel === "jobs" && <JobFilters loading={!!busy && !items.length} jobs={items} query={filter} search={setFilter} selected={selected}
            change={(next) => { change(next); saveFilters(next); }} />}
          {panel === "saved" && posts.length > 0 && <JobFilters keys={["role", "company"]} jobs={posts} query={filter} search={setFilter}
            selected={selected} change={change} />}
          {panel === "jobs" && tip}
          {["saved", "jobs", "me", "alerts"].includes(panel) && !busy &&
            (!problem || (panel === "jobs" && items.length > 0)) && (
            <>
              {!visible.length && (
                <p className="empty">
                  {filter || Object.values(selected).some(v => v.length)
                    ? "검색 결과가 없어요."
                    : {
                        saved: "아직 저장한 공고가 없어요.",
                        jobs: "현재 수집된 공고가 없어요.",
                        me: "아직 등록한 포트폴리오가 없어요.",
                        alerts: "저장한 공고에 중요한 변화가 생기면 알려드릴게요.",
                      }[panel]}
                </p>
              )}
              {visible.map((i) =>
                panel === "me" && i.proof ? (
                  <ExperienceCard key={i.evidence_id} work={i} busy={!!busy} disconnect={(work) => disconnect({ evidence_id: work.evidence_id })} />
                ) : panel === "me" ? (
                  <details key={i.evidence_id}>
                    <summary>
                      {i.title}
                      <ChevronDown />
                    </summary>
                    <p className="original">{i.excerpt}</p>
                    <button type="button" className="plain" disabled={!!busy}
                      onClick={() => disconnect({ evidence_id: i.evidence_id })}>이 문서 삭제</button>
                  </details>
                ) : (
                  <div key={i.id || i.posting_id} className="listing">
                    <button className="item" onClick={() => selectPosting(i)}>
                      <span>
                        {i.company} · {i.position}
                        {panel === "jobs" && <small>{[i.location, i.seniority, i.employment].filter(Boolean).join(" · ")}</small>}
                        <small>
                          {panel === "alerts"
                            ? (i.read_at ? "읽음 · " : "새 소식 · ") + alertInfo(i).cause
                            : panel === "jobs" && !i.saved
                              ? "저장하고 분석하기"
                              : "대화 열기"}
                        </small>
                      </span>
                      <ChevronRight />
                    </button>
                    {panel === "alerts" && <AlertChanges alert={i} />}
                    {panel === "jobs" && i.source_url?.startsWith("https://") && (
                      <a href={i.source_url} rel="noopener noreferrer" target="_blank">
                        원문 보기 ↗
                      </a>
                    )}
                  </div>
                ),
              )}
            </>
          )}
          {pending}
          {panel !== "jobs" && tip}
        </Dialog>
      )}
    </div>
  );
}

function PostingPicker({ label, action, posts, disabled, start }) {
  const [id, pick] = useState("");
  return <div className="interviewPicker">
    <PostingSelect label={label} posts={posts} value={id} change={pick} disabled={disabled} />
    <button className="primary" disabled={disabled || !id} onClick={() => start(id)}>{action}</button>
  </div>;
}

// 알림 한 건에서 판단이 바뀐 요건과 이유(#111). 판단 자체는 적합도 검증이 내리고, 여기서는 이전·이후만 보인다
function AlertChanges({ alert }) {
  const info = alertInfo(alert);
  return (
    <div className="alertChanges">
      <p>
        {info.decision && <strong>{info.decision} · </strong>}
        {alert.reason}
      </p>
      <Coverage values={alert.changes?.coverage} />
      {info.requirements.length > 0 && (
        <ul>
          {info.requirements.map((r) => (
            <li key={r.key}>
              <span>{r.text}</span>
              <small>
                {r.before} → {r.after}
                {r.postingChanged && " · 공고 문구가 바뀜"}
              </small>
              {r.note && <small className="note">{r.note}</small>}
              {r.commits.map(c => (
                <a key={c.url} href={c.url} target="_blank" rel="noopener noreferrer">
                  커밋 원문 · {c.label} ↗
                </a>
              ))}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
