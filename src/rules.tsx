import { t, locale } from "./i18n";
import { useEffect, useState } from "react";
import { api, request, type Catalog } from "./catalog";
import { Exceptions } from "./exceptions";
import "./rules.css";

export type Target = {
  domain: string;
  path: string | null;
  method: string;
  site_name?: string;
  action_name?: string;
};
export function BlockOptions({
  target,
  reply,
  busy,
  enabled,
}: {
  target: Target;
  reply: (decision: string, options?: object) => void;
  busy: boolean;
  enabled: boolean;
}) {
  const [open, show] = useState(false);
  const [extent, setExtent] = useState(target.path ? "path" : "domain");
  const [scope, setScope] = useState("global");
  return (
    <div className="block-options catalog">
      <b>
        {target.method} · {target.domain}
      </b>
      <p>
        {target.path ?? t("Caminho oculto")}{" "}
        {target.site_name &&
          " · " + target.site_name + " / " + target.action_name}
      </p>
      {open ? (
        <>
          <h4>{t("Criar regra de bloqueio")}</h4>
          <label>
            {t("Bloquear")}{" "}
            <select value={extent} onChange={(e) => setExtent(e.target.value)}>
              {target.path && (
                <option value="path">
                  {t("Apenas este caminho (")}
                  {target.path})
                </option>
              )}
              <option value="domain">{t("Todo o domínio")}</option>
              <option value="subdomains">{t("Domínio e subdomínios")}</option>
            </select>
          </label>
          <label>
            {t("Aplicar a")}{" "}
            <select value={scope} onChange={(e) => setScope(e.target.value)}>
              <option value="global">{t("Todos os sites")}</option>
              {target.site_name && (
                <option value="site">
                  {t("Apenas")} {target.site_name}
                </option>
              )}
              {target.action_name && (
                <option value="action">
                  {t("Apenas")} {target.action_name}
                </option>
              )}
            </select>
          </label>
          <p>{t("O bloqueio aplica-se a todos os métodos HTTP.")}</p>
          <div className="commands">
            <button onClick={() => show(false)}>{t("Cancelar")}</button>
            <button
              className="outline"
              disabled={busy}
              onClick={() => reply("block_and_remember", { extent, scope })}
            >
              {t("Confirmar bloqueio e continuar")}{" "}
            </button>
          </div>
        </>
      ) : (
        <div className="commands">
          <button
            className="outline"
            disabled={busy}
            onClick={() => reply("block")}
          >
            {t("Bloquear e continuar")}{" "}
          </button>
          {enabled && (
            <button
              className="outline"
              disabled={busy}
              onClick={() => show(true)}
            >
              {t("Bloquear sempre e continuar")}{" "}
            </button>
          )}
        </div>
      )}
    </div>
  );
}

const categories = [
  "Publicidade",
  "Analytics",
  "Telemetria",
  "Personalização",
  "Outro",
];
const blank = {
  name: "",
  domain: "",
  path: "",
  method: "*",
  category: "Outro",
  description: "",
  active: true,
  subdomains: false,
  match: "exact",
  site_id: null as number | null,
  action_id: null as number | null,
};
type Draft = typeof blank;
type Block = Draft & {
  id: number;
  system: boolean;
  usage_count: number;
  last_used_at: number | null;
};
type Observation = {
  id: number;
  origin: string;
  path: string | null;
  method: string;
  decision: string;
  rule_id: number | null;
  action_name: string;
  site_name: string;
  eligible: boolean;
  field_names: string[];
  content_type: string;
  occurrences: number;
  last_seen: number;
};
type History = { counts: Record<string, number>; items: Observation[] };
export function Rules({
  enabled,
  catalog,
}: {
  enabled: boolean;
  catalog: Catalog;
}) {
  const labels: Record<string, string> = {
    blocked: t("Bloqueado"),
    manual: t("Aprovação manual"),
    automatic: t("Aprovação automática"),
    review: t("Apresentado para aprovação"),
  };
  const date = (v: number) => new Date(v * 1000).toLocaleString(locale);
  const tabs = [
    t("Bloqueios"),
    t("Aprovações automáticas"),
    t("Pedidos observados"),
  ];
  const [tab, select] = useState(0);
  const [blocks, setBlocks] = useState<Block[]>([]);
  const [history, setHistory] = useState<History>({ counts: {}, items: [] });
  const [draft, edit] = useState<Draft | null>(null);
  const [key, setKey] = useState<number>();
  const [error, warn] = useState("");
  const [busy, lock] = useState(false);
  const [query, search] = useState("");
  const [state, filter] = useState("");
  const [category, choose] = useState("");
  const [sample, test] = useState("");
  const [result, report] = useState("");
  const counts = history.counts;
  async function refresh(path?: string, method = "POST", body?: unknown) {
    lock(true);
    warn("");
    try {
      if (path) {
        await request(path, method, body);
        edit(null);
        if (path.startsWith("block-rules") && method === "POST" && tab === 2) {
          select(0);
          search("");
          choose("");
          filter("");
        }
      }
      const [rules, log] = await Promise.all([
        api<Block[]>("block-rules"),
        api<History>("observed-requests"),
      ]);
      setBlocks(rules);
      setHistory(log);
      if (path?.endsWith("/approve")) select(1);
    } catch (e) {
      warn((e as Error).message);
    } finally {
      lock(false);
    }
  }
  useEffect(() => {
    if (enabled) void refresh();
  }, [enabled, tab]);
  if (!enabled)
    return (
      <section>
        {t(
          "Configura as chaves do LPA e inicia sessão para gerir as regras.",
        )}{" "}
      </section>
    );
  function start(values: Draft = blank, id?: number) {
    edit(values);
    setKey(id);
    test("");
    report("");
    warn("");
    window.scrollTo(0, 0);
  }
  function change(values: Partial<Draft>) {
    if (draft) edit({ ...draft, ...values });
    report("");
  }
  function domainInput(value: string) {
    if (value.includes("/") || value.includes("?") || value.includes("#")) {
      try {
        const parsed = new URL(
          value.includes("://") ? value : "https://" + value,
        );
        if (parsed.hostname) {
          change({
            domain: parsed.hostname,
            path: parsed.pathname === "/" ? "" : parsed.pathname,
          });
          return;
        }
      } catch {}
    }
    change({ domain: value });
  }
  const contains = (s: string) =>
    s.toLowerCase().includes(query.trim().toLowerCase());
  const scopeName = (r: Block) =>
    r.action_id
      ? catalog.actions.find((a) => a.id === r.action_id)?.name
      : r.site_id
        ? catalog.sites.find((s) => s.id === r.site_id)?.name
        : "Global";
  const shown = blocks.filter(
    (r) =>
      contains(
        [r.name, r.domain, r.path, r.description, scopeName(r)].join(" "),
      ) &&
      (!state || String(r.active) === state) &&
      (!category || r.category === category),
  );
  const observed = history.items.filter((r) =>
    contains(
      [r.origin, r.path, r.action_name, r.site_name, labels[r.decision]].join(
        " ",
      ),
    ),
  );
  return (
    <div className="rule-center">
      <section>
        <div className="tools">
          <b>{t("Últimas 24 horas")}</b>
          <button className="outline" disabled={busy} onClick={() => refresh()}>
            {t("Atualizar dados")}{" "}
          </button>
        </div>
        <div className="rule-stats">
          {["blocked", "automatic", "manual"].map((k, i) => (
            <div key={k}>
              <strong>{counts[k] || 0}</strong>
              {
                [
                  t("Bloqueados"),
                  t("Aprovações automáticas"),
                  t("Aprovações manuais"),
                ][i]
              }
            </div>
          ))}
        </div>
        <div className="rule-tabs">
          {tabs.map((name, i) => (
            <button
              key={i}
              aria-pressed={tab === i}
              onClick={() => {
                select(i);
                search("");
                edit(null);
                warn("");
              }}
            >
              {name}
            </button>
          ))}
        </div>
      </section>
      {error && <aside role="alert">{error}</aside>}
      {draft ? (
        <section className="catalog">
          <h3>{key ? t("Editar bloqueio") : t("Novo bloqueio")}</h3>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              void refresh(
                key ? "block-rules/" + key : "block-rules",
                key ? "PUT" : "POST",
                draft,
              );
            }}
          >
            <div className="rule-form">
              <label>
                {t("Nome")}{" "}
                <input
                  required
                  maxLength={150}
                  value={draft.name}
                  onChange={(e) => change({ name: e.target.value })}
                />
              </label>
              <label>
                {t("Domínio ou URL")}{" "}
                <input
                  required
                  value={draft.domain}
                  onChange={(e) => domainInput(e.target.value)}
                />
              </label>
              <label>
                {t("Caminho opcional")}{" "}
                <input
                  placeholder="/events"
                  value={draft.path}
                  onChange={(e) =>
                    change({ path: e.target.value.split(/[?#]/)[0] })
                  }
                />
              </label>
              <label>
                {t("Correspondência do caminho")}{" "}
                <select
                  value={draft.match}
                  onChange={(e) => change({ match: e.target.value })}
                >
                  <option value="exact">{t("Exata")}</option>
                  <option value="prefix">{t("Por prefixo")}</option>
                </select>
              </label>
              <label>
                {t("Método HTTP")}{" "}
                <select
                  value={draft.method}
                  onChange={(e) => change({ method: e.target.value })}
                >
                  <option value="*">{t("Todos")}</option>
                  {[
                    "GET",
                    "POST",
                    "PUT",
                    "PATCH",
                    "DELETE",
                    "HEAD",
                    "OPTIONS",
                  ].map((m) => (
                    <option key={m}>{m}</option>
                  ))}
                </select>
              </label>
              <label>
                {t("Categoria")}{" "}
                <select
                  value={draft.category}
                  onChange={(e) => change({ category: e.target.value })}
                >
                  {categories.map((c) => (
                    <option key={c} value={c}>
                      {t(c)}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                {t("Aplicar a")}{" "}
                <select
                  value={
                    draft.site_id
                      ? "s" + draft.site_id
                      : draft.action_id
                        ? "a" + draft.action_id
                        : ""
                  }
                  onChange={(e) => {
                    const v = e.target.value;
                    change({
                      site_id: v.startsWith("s") ? Number(v.slice(1)) : null,
                      action_id: v.startsWith("a") ? Number(v.slice(1)) : null,
                    });
                  }}
                >
                  <option value="">{t("Todos os sites e ações")}</option>
                  {catalog.sites.map((s) => (
                    <optgroup key={s.id} label={s.name}>
                      <option value={"s" + s.id}>
                        {t("Todo o site ·")} {s.name}
                      </option>
                      {catalog.actions
                        .filter((a) => a.site_id === s.id)
                        .map((a) => (
                          <option key={a.id} value={"a" + a.id}>
                            {s.name} / {a.name}
                          </option>
                        ))}
                    </optgroup>
                  ))}
                </select>
              </label>
              <label>
                {t("Descrição")}{" "}
                <input
                  maxLength={500}
                  value={draft.description}
                  onChange={(e) => change({ description: e.target.value })}
                />
              </label>
              <label>
                <input
                  type="checkbox"
                  checked={draft.subdomains}
                  onChange={(e) => change({ subdomains: e.target.checked })}
                />{" "}
                {t("Incluir subdomínios")}{" "}
              </label>
              <label>
                <input
                  type="checkbox"
                  checked={draft.active}
                  onChange={(e) => change({ active: e.target.checked })}
                />{" "}
                {t("Ativo")}{" "}
              </label>
            </div>
            <div className="commands">
              <input
                aria-label={t("URL de teste")}
                placeholder={t("URL para testar a correspondência")}
                value={sample}
                onChange={(e) => {
                  test(e.target.value);
                  report("");
                }}
              />
              <button
                className="outline"
                type="button"
                disabled={!sample}
                onClick={async () => {
                  try {
                    const res = await request("block-rules/preview", "POST", {
                      rule: draft,
                      url: sample,
                      method: draft.method === "*" ? "POST" : draft.method,
                      site_id: draft.site_id,
                      action_id: draft.action_id,
                    });
                    report(
                      (await res.json()).matches
                        ? t("O URL corresponde à regra.")
                        : t("O URL não corresponde à regra."),
                    );
                  } catch (e) {
                    report((e as Error).message);
                  }
                }}
              >
                {t("Testar URL")}{" "}
              </button>
            </div>
            <p role="status">{result}</p>
            <div className="commands">
              <button
                type="button"
                onClick={() => {
                  edit(null);
                  warn("");
                }}
              >
                {t("Cancelar")}{" "}
              </button>
              <button className="primary" disabled={busy}>
                {t("Guardar regra")}{" "}
              </button>
            </div>
          </form>
        </section>
      ) : tab === 1 ? (
        <Exceptions enabled={enabled} />
      ) : (
        <section className="catalog">
          <div className="tools">
            <input
              type="search"
              placeholder={t("Pesquisar domínio…")}
              aria-label={t("Pesquisar domínio")}
              value={query}
              onChange={(e) => search(e.target.value)}
            />
            {tab === 0 && (
              <>
                <select
                  aria-label={t("Categoria")}
                  value={category}
                  onChange={(e) => choose(e.target.value)}
                >
                  <option value="">{t("Todas as categorias")}</option>
                  {categories.map((c) => (
                    <option key={c} value={c}>
                      {t(c)}
                    </option>
                  ))}
                </select>
                <select
                  aria-label={t("Estado")}
                  value={state}
                  onChange={(e) => filter(e.target.value)}
                >
                  <option value="">{t("Todos os estados")}</option>
                  <option value="true">{t("Ativos")}</option>
                  <option value="false">{t("Inativos")}</option>
                </select>
                <button className="primary" onClick={() => start()}>
                  {t("+ Novo bloqueio")}{" "}
                </button>
              </>
            )}
          </div>
          {tab === 0
            ? shown.map((r) => {
                const path = "block-rules/" + r.id;
                return (
                  <article key={r.id}>
                    <div className="entry">
                      <b>
                        {r.subdomains ? "*." : ""}
                        {r.domain}
                        {r.path}
                        {r.match === "prefix" ? "*" : ""}
                      </b>
                      <span className={r.active ? "enabled" : ""}>
                        {r.active ? t("Ativo") : t("Inativo")}
                      </span>
                      <p>
                        {r.method === "*" ? t("Todos os métodos") : r.method} ·{" "}
                        {t(r.category)} · {r.system ? t("Sistema") : "Manual"} ·{" "}
                        {scopeName(r)}
                      </p>
                      <details>
                        <summary>
                          #{r.id} · {r.usage_count} {t("utilizações")}{" "}
                        </summary>
                        <p>
                          {r.name} · {r.description}
                        </p>
                        {t("Última utilização ·")}{" "}
                        {r.last_used_at ? date(r.last_used_at) : t("Nunca")}
                      </details>
                    </div>
                    <div className="commands">
                      <button
                        className="outline"
                        onClick={() =>
                          start(
                            Object.fromEntries(
                              Object.keys(blank).map((k) => [
                                k,
                                r[k as keyof Draft],
                              ]),
                            ) as Draft,
                            r.id,
                          )
                        }
                      >
                        {t("Editar")}{" "}
                      </button>
                      <button
                        className="outline"
                        disabled={busy}
                        onClick={() =>
                          refresh(path, "PATCH", { active: !r.active })
                        }
                      >
                        {r.active ? t("Desativar") : t("Ativar")}
                      </button>
                      <button
                        className="outline danger"
                        disabled={busy}
                        onClick={() => {
                          if (
                            confirm(
                              (r.system
                                ? t("Restaurar padrão de") + " "
                                : t("Eliminar") + " ") +
                                r.name +
                                "?",
                            )
                          )
                            void refresh(
                              path + (r.system ? "/restore" : ""),
                              r.system ? "POST" : "DELETE",
                              r.system ? {} : undefined,
                            );
                        }}
                      >
                        {r.system ? t("Restaurar padrão") : t("Eliminar")}
                      </button>
                    </div>
                  </article>
                );
              })
            : observed.map((r) => (
                <article key={r.id}>
                  <div className="entry">
                    <b>
                      {r.method} · {r.origin}
                      {r.path ?? "/…"}
                    </b>
                    <p>
                      {labels[r.decision]} {r.rule_id && "#" + r.rule_id} ·{" "}
                      {r.occurrences} {t("ocorrências ·")} {date(r.last_seen)}
                    </p>
                    {r.action_name && (
                      <p>
                        {r.site_name} / {r.action_name} · {r.content_type}{" "}
                        {r.field_names.join(", ")}
                      </p>
                    )}
                  </div>
                  <div className="commands">
                    <button
                      className="outline"
                      onClick={() => {
                        const domain = new URL(r.origin).hostname;
                        start({
                          ...blank,
                          name: domain,
                          domain,
                          path: r.path || "",
                          method: r.method,
                        });
                      }}
                    >
                      {t("Criar bloqueio")}{" "}
                    </button>
                    {r.eligible && (
                      <button
                        className="outline"
                        disabled={busy}
                        onClick={() => {
                          if (
                            confirm(
                              t("Autorizar") +
                                " " +
                                r.method +
                                " " +
                                t("em qualquer caminho de") +
                                " " +
                                r.origin +
                                " " +
                                t("para") +
                                " " +
                                r.site_name +
                                " / " +
                                r.action_name +
                                " " +
                                t("com estes campos e quaisquer valores?") +
                                " " +
                                r.field_names.join(", ") +
                                " " +
                                t(
                                  "Esta autorização aplica-se a partir da próxima execução. Os bloqueios têm prioridade.",
                                ),
                            )
                          )
                            void refresh(
                              "observed-requests/" + r.id + "/approve",
                              "POST",
                              {},
                            );
                        }}
                      >
                        {t("Autorizar automaticamente")}{" "}
                      </button>
                    )}
                  </div>
                </article>
              ))}
          {!busy && !(tab === 0 ? shown : observed).length && (
            <p className="empty">{t("Sem registos para apresentar.")}</p>
          )}
        </section>
      )}
    </div>
  );
}
