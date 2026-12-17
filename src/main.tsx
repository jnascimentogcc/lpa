import { t, locale, LanguagePicker, useLanguage } from "./i18n";
import { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import {
  Activity,
  ArrowUpRight,
  Check,
  ChevronDown,
  Clock3,
  Globe2,
  History,
  Layers3,
  LayoutDashboard,
  Play,
  ShieldCheck,
  Square,
  Terminal,
  Workflow,
  X,
  KeyRound,
  Radio,
} from "lucide-react";
import "./style.css";
import { Rules, BlockOptions, type Target } from "./rules";
import { RuleNotice, type Operation } from "./exceptions";
import {
  api,
  CatalogPage,
  CopyLink,
  loadCatalog,
  type Site,
  type Action,
  type Catalog,
  type Kind,
  type Choice,
} from "./catalog";

type Run = {
  id: string;
  source?: "api" | "panel";
  site_slug?: string;
  action_slug?: string;
  decisions?: {
    decision: string;
    channel?: string;
    time: number;
    step: number;
  }[];
  status: string;
  step: number;
  url: string;
  result?: string;
  goal?: string;
  criterion?: string;
  criterionSource?: "user" | "inferred";
  validation?: {
    status: "met" | "partial" | "unmet";
    explanation: string;
    evidence: string[];
  };
  phase?: "planning" | "executing" | "validating" | "finished";
  seconds?: number;
  checks?: number;
  tokens?: { input: number; output: number };
  finalUrl?: string;
  screenshot?: boolean;
  events: { time: string; text: string }[];
  blocked?: Record<string, number>;
  pending?: {
    target?: Target;
    exception?: Operation;
    exception_reason?: string;
    expires_at?: number;
    token: string;
    question?: string;
    mode?: string;
    url?: string;
    action?: string;
    fields?: { label: string; value: string | boolean; kind: string }[];
  };
};
type Data = {
  exceptionsEnabled?: boolean;
  agentVersion?: string;
  configured: boolean;
  model: string;
  urls: string[];
  current?: Run;
  history: Run[];
};
function AccessGate() {
  useLanguage();
  const [locked, setLocked] = useState<boolean>();
  const [error, setError] = useState("");
  async function check() {
    try {
      const res = await fetch("/health");
      if (res.status === 404) {
        setLocked(false);
        return;
      }
      if (!res.ok) throw Error();
      setLocked(!!(await res.json()).loginRequired);
      setError("");
    } catch {
      setError(t("Não foi possível contactar o servidor."));
    }
  }
  useEffect(() => {
    void check();
  }, []);
  if (locked === false) return <App check={check} />;
  return (
    <main className="panel-login">
      <section>
        <LanguagePicker />
        <h2>
          <KeyRound />
          {t("Acesso ao LPA")}{" "}
        </h2>
        {error && <aside role="alert">{error}</aside>}
        {locked === undefined ? (
          error ? (
            <button onClick={check}>{t("Tentar novamente")}</button>
          ) : (
            <p>{t("A ligar…")}</p>
          )
        ) : (
          <form
            onSubmit={async (e) => {
              e.preventDefault();
              const input = e.currentTarget.elements.namedItem(
                "panelKey",
              ) as HTMLInputElement;
              const key = input.value.trim();
              input.value = "";
              try {
                const res = await fetch("/session", {
                  method: "POST",
                  headers: {
                    "Content-Type": "application/json",
                    "X-Panel-Key": key,
                  },
                  body: "{}",
                });
                if (!res.ok) {
                  setError(t("Chave de aprovação inválida."));
                  return;
                }
                await check();
              } catch {
                setError(t("Não foi possível iniciar sessão."));
              }
            }}
          >
            <label htmlFor="panelKey">{t("Chave de aprovação")}</label>
            <input
              id="panelKey"
              name="panelKey"
              type="password"
              autoComplete="off"
              required
            />
            <p className="hint">
              {t(
                "Usa a chave LPA_APPROVAL_KEY do servidor local. A sessão dura oito horas.",
              )}{" "}
            </p>
            <button className="primary">{t("Entrar")}</button>
          </form>
        )}
      </section>
    </main>
  );
}

function App({ check }: { check: () => Promise<void> }) {
  const labels: Record<string, string> = {
    running: t("Em execução"),
    approval: t("Aguarda aprovação"),
    question: t("Aguarda resposta"),
    error: t("Erro"),
    cancelled: t("Interrompida"),
    done: t("Concluída"),
    partial: t("Parcialmente concluída"),
    rejected: t("Rejeitada"),
    idle: t("Em espera"),
  };
  const examples = [
    t(
      "Preenche o formulário de criação de cliente com o nome João Silva, email joao@exemplo.pt, residente em Lisboa, e seleciona o plano Premium.",
    ),
    t(
      "Regista Ana Costa, do Porto, com o email ana@example.org, no plano Essencial. É cliente empresarial da Atlas e quer receber novidades.",
    ),
    t(
      "Cria um cliente chamado Luís Santos, de Coimbra, no plano Premium. Pergunta-me o email.",
    ),
  ];
  const [data, setData] = useState<Data>(),
    [online, connect] = useState(false),
    [draftGoal, edit] = useState<string>(),
    [criterion, setCriterion] = useState(""),
    [capture, setCapture] = useState(true),
    [address, choose] = useState<string>(),
    [manual, setManual] = useState(false),
    [page, navigate] = useState<Kind | "panel" | "history" | "exceptions">(
      "panel",
    ),
    [catalog, setCatalog] = useState<Catalog>({ sites: [], actions: [] }),
    [siteId, setSite] = useState(0),
    [actionId, setAction] = useState(0),
    [values, setValues] = useState<Record<string, string>>({}),
    [loading, setLoading] = useState(true),
    [selected, select] = useState(""),
    [answer, setAnswer] = useState(""),
    [error, warn] = useState(""),
    [busy, lock] = useState(false);
  const goal = draftGoal ?? examples[0];
  const past = page === "history";
  const managing = page === "sites" || page === "actions";
  const site = catalog.sites.find((s) => s.id === siteId && s.active);
  const actions = catalog.actions.filter(
    (a) => a.site_id === site?.id && a.active,
  );
  const action = actions.find((a) => a.id === actionId);
  const parameters = [
    ...new Set(
      Array.from(
        (goal + "\n" + criterion).matchAll(
          /{{\s*([a-zA-Z_][a-zA-Z_0-9]{0,63})\s*}}/g,
        ),
        (m) => m[1],
      ),
    ),
  ];
  function configure(s?: Site, a?: Action) {
    setValues({});
    setSite(s?.id || 0);
    setAction(a?.id || 0);
    choose(s?.url);
    edit(a?.goal || "");
    setCriterion(a?.criterion || "");
    warn("");
    history.replaceState(
      null,
      "",
      s && a ? "/executar/" + s.slug + "/" + a.slug : "/",
    );
  }
  async function refresh(initial = false) {
    try {
      const next = await loadCatalog();
      setCatalog(next);
      if (initial && location.pathname.startsWith("/executar/")) {
        const parts = location.pathname.split("/");
        if (!/^\/executar\/[a-z0-9-]+\/[a-z0-9-]+$/.test(location.pathname))
          throw new Error(t("Link de execução inválido."));
        const result = await api<Choice>(
          "catalog/" + parts[2] + "/" + parts[3],
        );
        configure(result.site, result.action);
      } else if (siteId) {
        const s = next.sites.find((x) => x.id === siteId && x.active);
        const a = next.actions.find(
          (x) => x.id === actionId && x.active && x.site_id === s?.id,
        );
        if (
          !s ||
          (actionId && !a) ||
          s.updated_at !== site?.updated_at ||
          a?.updated_at !== action?.updated_at
        )
          configure(s, a);
      }
    } catch (e) {
      if (initial && location.pathname !== "/") {
        choose("");
        edit("");
      }
      warn((e as Error).message);
    } finally {
      setLoading(false);
    }
  }
  useEffect(() => {
    void refresh(true);
  }, []);
  useEffect(() => {
    let stopped = false,
      ws: WebSocket;
    function open() {
      if (stopped) return;
      ws = new WebSocket("ws://" + location.host + "/ws");
      ws.onmessage = (e) => {
        setData(JSON.parse(e.data));
        connect(true);
      };
      ws.onclose = () => {
        if (stopped) return;
        connect(false);
        void check();
        setTimeout(open, 1500);
      };
    }
    open();
    return () => {
      stopped = true;
      ws.close();
    };
  }, [locale]);
  const r = data?.current,
    s = r?.status || "idle",
    active = ["running", "approval", "question"].includes(s),
    pending = r?.pending;
  const url = (address ?? data?.urls[0] ?? "").trim();
  const remote = !data?.urls.includes(url);
  const valid = /^https?:\/\//i.test(url) && URL.canParse(url);
  useEffect(() => {
    if (pending && page === "panel")
      document
        .querySelector(".attention")
        ?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  }, [pending?.token, page]);
  async function post(path: string, body: object) {
    lock(true);
    warn("");
    try {
      if (!path && site) {
        const { site: saved, action: savedAction } = action
          ? await api<Choice>("catalog/" + site.slug + "/" + action.slug)
          : { site: await api<Site>("sites/" + site.id), action: undefined };
        if (
          !saved.active ||
          saved.updated_at !== site.updated_at ||
          savedAction?.updated_at !== action?.updated_at
        ) {
          throw new Error(
            t("O catálogo mudou. Revê a configuração antes de executar."),
          );
        }
      }
      const res = await fetch("/api/runs" + path, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      if (!res.ok) {
        const msg = (await res.json()).detail;
        throw Error(typeof msg === "string" ? msg : t("Pedido inválido."));
      }
      setAnswer("");
      if (!path) setValues({});
    } catch (e) {
      if (!path && site) await refresh();
      warn((e as Error).message);
    } finally {
      lock(false);
    }
  }
  const reply = (decision: string, options: object = {}) =>
    post("/" + r?.id + "/reply", {
      token: pending?.token,
      decision,
      answer,
      ...options,
    });
  return (
    <>
      <header>
        <nav>
          <strong>
            <Layers3 /> LPA
          </strong>
          <button
            className={page === "panel" ? "chosen" : ""}
            onClick={() => navigate("panel")}
          >
            <LayoutDashboard /> {t("Painel")}{" "}
          </button>
          <button
            className={page === "sites" ? "chosen" : ""}
            onClick={() => navigate("sites")}
          >
            <Globe2 />
            Sites
          </button>
          <button
            className={page === "actions" ? "chosen" : ""}
            onClick={() => navigate("actions")}
          >
            <Workflow />
            {t("Ações")}{" "}
          </button>
          <button
            className={page === "exceptions" ? "chosen" : ""}
            onClick={() => navigate("exceptions")}
          >
            <ShieldCheck />
            {t("Regras")}{" "}
          </button>
          <button
            className={past ? "chosen" : ""}
            onClick={() => navigate("history")}
          >
            <History /> {t("Histórico")}{" "}
          </button>
          <span className="connection">
            <i className={online ? "on" : ""} />
            {online ? t("Ligado") : t("A ligar…")}
          </span>
          <LanguagePicker />
        </nav>
      </header>
      <main>
        <div className="intro">
          <div>
            <h1>
              {page === "exceptions"
                ? t("Regras")
                : page === "sites"
                  ? "Sites"
                  : page === "actions"
                    ? t("Ações")
                    : past
                      ? t("Histórico")
                      : t("Painel de controlo")}
            </h1>
            <p>
              {page === "exceptions"
                ? t("Gere bloqueios, aprovações automáticas e pedidos de rede.")
                : page === "sites"
                  ? t("Gere os endereços de partida das tuas tarefas.")
                  : page === "actions"
                    ? t(
                        "Guarda instruções e critérios de conclusão para cada site.",
                      )
                    : past
                      ? t("Consulta as últimas 50 execuções locais.")
                      : t(
                          "Descreve a tarefa e acompanha o agente em tempo real.",
                        )}
            </p>
          </div>
          <code>
            <Workflow />
            {data?.model || "OpenAI"}
          </code>
        </div>
        {online && data?.agentVersion !== "1.8.0" && (
          <aside role="alert">
            {t(
              "Servidor desatualizado. Reinicia o LPA antes de executar tarefas.",
            )}{" "}
          </aside>
        )}
        {pending && page !== "panel" && (
          <aside>
            {t("O agente aguarda uma resposta.")}{" "}
            <button onClick={() => navigate("panel")}>
              {t("Voltar ao painel")}
            </button>
          </aside>
        )}
        {managing && error && <aside role="alert">{error}</aside>}
        {page === "exceptions" ? (
          <Rules catalog={catalog} enabled={!!data?.exceptionsEnabled} />
        ) : managing ? (
          <CatalogPage
            key={page}
            kind={page}
            catalog={catalog}
            refresh={() => refresh()}
          />
        ) : past ? (
          <section>
            {!data?.history.length && (
              <p>{t("Ainda não existem execuções.")}</p>
            )}
            {data?.history.map((x) => (
              <div key={x.id}>
                <button
                  className="row"
                  onClick={() => select(selected === x.id ? "" : x.id)}
                >
                  <Clock3 />
                  {x.events[0] &&
                    new Date(x.events[0].time).toLocaleString(locale)}{" "}
                  <span>{labels[x.status]}</span>
                  <ChevronDown />
                </button>
                {selected === x.id && (
                  <>
                    <Metrics run={x} />
                    <Events run={x} />
                    {x.decisions?.map((d, i) => (
                      <p key={i} className="hint">
                        {new Date(d.time * 1000).toLocaleString(locale)}{" "}
                        {t("· Passo")} {d.step} ·{" "}
                        {d.channel === "api"
                          ? "API"
                          : d.channel === "panel"
                            ? t("Painel")
                            : d.channel === "exception"
                              ? t("Exceção")
                              : t("Sistema")}{" "}
                        ·{" "}
                        {
                          (
                            {
                              approve: t("Aprovado"),
                              approve_and_remember: t(
                                "Aprovado com pedido de exceção",
                              ),
                              automatic: t("Aprovação automática"),
                              block: t("Bloqueado"),
                              block_and_remember: t("Bloqueado com regra"),
                              reject: t("Rejeitado"),
                              answer: t("Respondido"),
                              expired: t("Expirado"),
                            } as Record<string, string>
                          )[d.decision]
                        }
                      </p>
                    ))}
                  </>
                )}
              </div>
            ))}
          </section>
        ) : (
          <>
            {error && (
              <aside role="alert">
                {error}
                <button onClick={() => warn("")}>
                  <X />
                </button>
              </aside>
            )}
            <div className="grid">
              <div className="col">
                <section>
                  <h2>
                    <Terminal />
                    {t("Configurar execução")}{" "}
                  </h2>
                  <div className="pickers">
                    <div>
                      <label htmlFor="site">Site</label>
                      <select
                        id="site"
                        disabled={active || loading || busy}
                        value={siteId}
                        onChange={(e) =>
                          configure(
                            catalog.sites.find(
                              (s) => s.id === Number(e.target.value),
                            ),
                          )
                        }
                      >
                        <option value="0">{t("Execução livre")}</option>
                        {catalog.sites
                          .filter((s) => s.active)
                          .map((s) => (
                            <option key={s.id} value={s.id}>
                              {s.name}
                            </option>
                          ))}
                      </select>
                    </div>
                    <div>
                      <label htmlFor="action">{t("Ação")}</label>
                      <select
                        id="action"
                        disabled={active || loading || busy || !site}
                        value={actionId}
                        onChange={(e) =>
                          configure(
                            site,
                            actions.find(
                              (a) => a.id === Number(e.target.value),
                            ),
                          )
                        }
                      >
                        <option value="0">{t("Instruções livres")}</option>
                        {actions.map((a) => (
                          <option key={a.id} value={a.id}>
                            {a.name}
                          </option>
                        ))}
                      </select>
                    </div>
                  </div>
                  {site && action && (
                    <div className="linkbar">
                      <p className="hint">
                        {t("O link usa a versão guardada.")}
                      </p>
                      <CopyLink key={action.id} site={site} action={action} />
                    </div>
                  )}
                  <label htmlFor="url">
                    {t("URL inicial")}{" "}
                    {!remote ? (
                      <a href={url} target="_blank" rel="noreferrer">
                        {t("Abrir demonstração")} <ArrowUpRight />
                      </a>
                    ) : (
                      <button disabled={active} onClick={() => configure()}>
                        {t("Voltar à demonstração")}{" "}
                      </button>
                    )}
                  </label>
                  <div className="select">
                    <Globe2 />
                    <input
                      type="url"
                      id="url"
                      list="sites"
                      disabled={active}
                      value={address ?? data?.urls[0] ?? ""}
                      onChange={(e) => {
                        if (
                          !remote &&
                          examples.includes(goal) &&
                          !data?.urls.includes(e.target.value)
                        )
                          edit("");
                        choose(e.target.value);
                      }}
                      placeholder="https://…"
                      onFocus={(e) => e.target.select()}
                    />
                    <datalist id="sites">
                      {data?.urls.map((u) => (
                        <option key={u} value={u} />
                      ))}
                    </datalist>
                  </div>
                  {remote && (
                    <div className="notice">
                      <b>{t("Aplicação real")}</b>
                      <p>
                        {t(
                          "A página e as instruções são enviadas à OpenAI. Não incluas segredos. O agente navega, preenche e aceita cookies automaticamente. Revê os pedidos de gravação e envio.",
                        )}{" "}
                      </p>
                      <label>
                        <input
                          type="checkbox"
                          checked={manual}
                          disabled={active}
                          onChange={(e) => setManual(e.target.checked)}
                        />
                        {t("Iniciar sessão manualmente antes da tarefa")}{" "}
                      </label>
                      {manual && (
                        <p>
                          {t(
                            "Até entregares o controlo, operas diretamente no Chromium. Os teus pedidos são enviados sem confirmação adicional.",
                          )}{" "}
                        </p>
                      )}
                    </div>
                  )}
                  <label htmlFor="goal">{t("O que queres automatizar?")}</label>
                  <div className="input">
                    <textarea
                      id="goal"
                      value={goal}
                      disabled={active}
                      maxLength={3000}
                      onChange={(e) => edit(e.target.value)}
                      placeholder={t("Descreve a tarefa…")}
                    />
                    <footer>
                      <button disabled={active} onClick={() => edit("")}>
                        {t("Limpar")}{" "}
                      </button>
                      {goal.length} / 3000
                    </footer>
                  </div>
                  {!remote && (
                    <div className="examples">
                      {t("Exemplos")}{" "}
                      {[t("Particular"), t("Empresa"), t("Pedir dados")].map(
                        (title, i) => (
                          <button
                            disabled={active}
                            key={title}
                            onClick={() => edit(examples[i])}
                          >
                            {title}
                          </button>
                        ),
                      )}
                    </div>
                  )}
                  <label htmlFor="criterion">
                    {t("Critério de conclusão")} <small>{t("Opcional")}</small>
                  </label>
                  <div className="input criterion">
                    <textarea
                      id="criterion"
                      disabled={active}
                      maxLength={2000}
                      value={criterion}
                      onChange={(e) => setCriterion(e.target.value)}
                      placeholder={t(
                        "Ex. O formulário está aberto e o campo de telefone está vazio.",
                      )}
                    />
                  </div>
                  <p className="hint">
                    {t(
                      "Se deixares em branco, o LLM deduz o critério a partir da instrução.",
                    )}{" "}
                  </p>
                  {parameters.length > 0 && (
                    <div className="run-params">
                      <h3>{t("Parâmetros desta execução")}</h3>
                      <p className="hint">
                        {t(
                          "Os valores serão enviados à OpenAI. Não incluas credenciais.",
                        )}{" "}
                      </p>
                      {parameters.map((name) => (
                        <div key={name}>
                          <label htmlFor={"param-" + name}>{name}</label>
                          <input
                            id={"param-" + name}
                            disabled={active || busy}
                            autoComplete="off"
                            maxLength={1000}
                            value={
                              Object.hasOwn(values, name) ? values[name] : ""
                            }
                            onChange={(e) =>
                              setValues({ ...values, [name]: e.target.value })
                            }
                          />
                        </div>
                      ))}
                    </div>
                  )}
                  <label className="capture">
                    <input
                      type="checkbox"
                      checked={capture}
                      disabled={active}
                      onChange={(e) => setCapture(e.target.checked)}
                    />
                    {t("Capturar o ecrã final com os campos ocultos")}{" "}
                  </label>
                  {active ? (
                    <button
                      className="stop"
                      disabled={busy || !online}
                      onClick={() => post("/" + r?.id + "/cancel", {})}
                    >
                      <Square />
                      {pending?.target
                        ? t("Cancelar tarefa")
                        : t("Interromper execução")}
                    </button>
                  ) : (
                    <button
                      className="primary"
                      disabled={
                        !online ||
                        data?.agentVersion !== "1.8.0" ||
                        loading ||
                        busy ||
                        !goal.trim() ||
                        parameters.some(
                          (k) => !Object.hasOwn(values, k) || !values[k].trim(),
                        ) ||
                        !valid
                      }
                      onClick={() =>
                        post("", {
                          action_id: action?.id,
                          site_id: site?.id,
                          goal,
                          url,
                          criterion: criterion.trim(),
                          parameters: Object.fromEntries(
                            parameters.map((k) => [k, values[k]]),
                          ),
                          capture,
                          manual: remote && manual,
                        })
                      }
                    >
                      <Play fill="currentColor" />
                      {t("Executar tarefa")}{" "}
                    </button>
                  )}
                  {data && !data.configured && (
                    <details>
                      <summary>
                        <KeyRound />
                        {t("Configurar chave da OpenAI")} <ChevronDown />
                      </summary>
                      {t(
                        "Define OPENAI_API_KEY no ficheiro .env na pasta LPA e reinicia o servidor.",
                      )}{" "}
                    </details>
                  )}
                </section>
                <section className={pending ? "attention" : ""}>
                  <h2>
                    <ShieldCheck />
                    {pending?.question ? t("Esclarecimento") : t("Aprovação")}
                  </h2>
                  {pending && r?.source === "api" && (
                    <p>
                      <b>{t("Pedido via API")}</b> · {r.site_slug} /{" "}
                      {r.action_slug}
                    </p>
                  )}
                  {pending?.expires_at && (
                    <p>
                      {t("Responder até às")}{" "}
                      {new Date(pending.expires_at * 1000).toLocaleTimeString(
                        locale,
                      )}
                    </p>
                  )}
                  {!pending ? (
                    <p>
                      {t(
                        "O agente pede a tua autorização antes de submeter o formulário.",
                      )}{" "}
                    </p>
                  ) : pending.question ? (
                    <>
                      <p>{pending.question}</p>
                      <input
                        aria-label={t("Resposta")}
                        value={answer}
                        maxLength={1000}
                        onChange={(e) => setAnswer(e.target.value)}
                      />
                      <button
                        className="primary"
                        disabled={!answer.trim() || busy}
                        onClick={() => reply("answer")}
                      >
                        {t("Responder")}{" "}
                      </button>
                    </>
                  ) : (
                    <>
                      <b>{pending.action}</b>
                      {!pending.target && <p>{pending.url ?? r?.url}</p>}
                      {pending.mode === "network" && (
                        <p>
                          {t(
                            "O site solicitou um envio. A pré-visualização pode omitir dados sensíveis, binários ou extensos. Bloqueia o pedido para continuar sem enviar os dados.",
                          )}{" "}
                        </p>
                      )}
                      {pending.fields
                        ?.filter((f) => f.kind !== "button")
                        .map((f, i) => (
                          <div key={i} className="field">
                            {f.label}
                            <b>
                              {typeof f.value === "boolean"
                                ? f.value
                                  ? t("Sim")
                                  : t("Não")
                                : f.value}
                            </b>
                          </div>
                        ))}
                      {pending.target && (
                        <BlockOptions
                          key={pending.token}
                          enabled={!!data?.exceptionsEnabled}
                          target={pending.target}
                          reply={reply}
                          busy={busy}
                        />
                      )}
                      {pending.exception && (
                        <RuleNotice op={pending.exception} />
                      )}
                      {pending.exception_reason && (
                        <p className="notice hint">
                          {t("Exceção indisponível.")}{" "}
                          {pending.exception_reason}
                        </p>
                      )}
                      <footer>
                        <button disabled={busy} onClick={() => reply("reject")}>
                          <X />
                          {pending.target
                            ? t("Interromper execução")
                            : t("Rejeitar")}
                        </button>
                        <button
                          className="primary"
                          disabled={busy}
                          onClick={() => reply("approve")}
                        >
                          <Check />
                          {pending.mode === "manual"
                            ? t("Entregar controlo")
                            : pending.exception || pending.target
                              ? t("Aprovar uma vez")
                              : t("Aprovar envio")}
                        </button>
                      </footer>
                      {pending.exception && (
                        <button
                          className="outline remember"
                          disabled={busy || !online}
                          onClick={() => reply("approve_and_remember")}
                        >
                          <ShieldCheck />
                          {t("Aprovar e adicionar exceção")}{" "}
                        </button>
                      )}
                    </>
                  )}
                </section>
              </div>
              <div className="col">
                <section className="status" aria-live="polite">
                  <div className="visual">
                    {Array.from({ length: 10 }, (_, i) => (
                      <span
                        key={i}
                        style={{
                          transform:
                            "translateY(" +
                            i * 5 +
                            "px) rotate(" +
                            i * 5 +
                            "deg)",
                        }}
                      />
                    ))}
                  </div>
                  <h2>
                    <Radio />
                    {t("Execução")}{" "}
                  </h2>
                  <h3>
                    <i
                      className={
                        active || s === "done"
                          ? "on"
                          : s === "error"
                            ? "err"
                            : ""
                      }
                    />
                    {s === "running" && r?.phase === "planning"
                      ? t("A definir critério")
                      : s === "running" && r?.phase === "validating"
                        ? t("A validar")
                        : labels[s]}
                  </h3>
                  {r?.source === "api" && (
                    <div>
                      API · {r.site_slug} / {r.action_slug}
                    </div>
                  )}
                  <footer>
                    {t("Ações realizadas")} <b>{r?.step || 0} / 30</b>
                  </footer>
                  <progress max="30" value={r?.step || 0} />
                </section>
                {r?.criterion && (
                  <section className="validation">
                    <h2>
                      <ShieldCheck />
                      {t("Validação")}{" "}
                      <small>
                        {r.criterionSource === "user"
                          ? t("Critério manual")
                          : t("Deduzido pelo LLM")}
                      </small>
                    </h2>
                    <p>{r.criterion}</p>
                    {r.validation && (
                      <>
                        <b>
                          {
                            {
                              met: t("Critério confirmado"),
                              partial: t("Critério parcialmente cumprido"),
                              unmet: t("Por confirmar"),
                            }[r.validation.status]
                          }
                        </b>
                        <p>{r.validation.explanation}</p>
                        {!!r.validation.evidence.length && (
                          <ul>
                            {r.validation.evidence.map((q, i) => (
                              <li key={i}>{q}</li>
                            ))}
                          </ul>
                        )}
                      </>
                    )}
                    {!active && (
                      <>
                        <Metrics run={r} />
                        <details>
                          <summary>
                            {t("Detalhes da execução")} <ChevronDown />
                          </summary>
                          <b>{t("Objetivo")}</b>
                          <p>{r.goal}</p>
                          <b>{t("Última página observada")}</b>
                          <p>{r.finalUrl || t("Indisponível")}</p>
                          {r.screenshot && (
                            <a
                              href={`/api/runs/${r.id}/screenshot`}
                              target="_blank"
                              rel="noreferrer"
                            >
                              {t("Ver captura final")} <ArrowUpRight />
                            </a>
                          )}
                        </details>
                      </>
                    )}
                  </section>
                )}
                <section className="activity">
                  <h2>
                    <Activity />
                    {t("Atividade")} <small>{r?.events.length || 0}</small>
                  </h2>
                  {r?.events.length ? (
                    <Events run={r} />
                  ) : (
                    <center>
                      <div>
                        <Activity />
                      </div>
                      <b>{t("Sem atividade")}</b>
                      <p>{t("Os passos do agente vão aparecer aqui.")}</p>
                    </center>
                  )}
                </section>
              </div>
            </div>
          </>
        )}
      </main>
    </>
  );
}
function Metrics({ run }: { run: Run }) {
  if (!run.tokens) return null;
  return (
    <div className="metrics">
      <span>{run.seconds?.toLocaleString(locale)} s</span>
      <span>
        {run.checks} {t("verificações")}
      </span>
      <span
        title={`${t("Entrada")} ${run.tokens.input} · ${t("Saída")} ${run.tokens.output}`}
      >
        {(run.tokens.input + run.tokens.output).toLocaleString(locale)} tokens
      </span>
    </div>
  );
}
function Events({ run }: { run: Run }) {
  return (
    <article
      ref={(a) => {
        if (a) a.scrollTop = a.scrollHeight;
      }}
    >
      {run.events.map((e, i) => (
        <div key={i}>
          <time>{new Date(e.time).toLocaleTimeString(locale)}</time>
          {e.text}
        </div>
      ))}
      {run.blocked && (
        <details>
          <summary>
            {Object.values(run.blocked).reduce((a, b) => a + b, 0)}{" "}
            {t("pedidos bloqueados")}{" "}
          </summary>
          {Object.entries(run.blocked).map(([domain, count]) => (
            <p key={domain}>
              {domain} · {count}
            </p>
          ))}
        </details>
      )}
    </article>
  );
}
createRoot(document.getElementById("root")!).render(<AccessGate />);
