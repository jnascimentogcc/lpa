import { t, locale } from "./i18n";
import { useEffect, useState } from "react";
import { ShieldCheck, Search, Trash2, RefreshCw } from "lucide-react";
import { api, request } from "./catalog";

export type Operation = {
  origin: string;
  operation_type: "interface" | "network";
  method: string;
  button: string;
  content_type: string;
  field_names: string[];
  site_name: string;
  action_name: string;
};
type Rule = Operation & {
  id: number;
  action_id: number;
  site_id: number;
  active: boolean;
  created_at: string;
  last_used_at: string | null;
  usage_count: number;
};

function description(op: Operation) {
  return op.operation_type === "network"
    ? op.method + " · " + (op.content_type || t("Campos no endereço"))
    : t("Botão «") + op.button + "»";
}

export function RuleNotice({ op }: { op: Operation }) {
  return (
    <div className="notice rule-notice">
      <b>
        {op.site_name} · {op.action_name}
      </b>
      <p>
        {op.origin} · {description(op)}
      </p>
      <p>
        {t("Campos abrangidos —")} {op.field_names.join(", ")}
      </p>
      <p>
        {t(
          "Ao adicionar a exceção, autorizas esta operação em qualquer caminho deste domínio, mesmo com valores diferentes. Aplica-se apenas a esta ação, a partir da próxima execução pelo painel ou pela API.",
        )}{" "}
      </p>
    </div>
  );
}

const endpoint = "approval-exceptions";
const date = (value: string | null) =>
  value ? new Date(value).toLocaleString(locale) : t("Nunca");
export function Exceptions({ enabled }: { enabled: boolean }) {
  const [rows, setRows] = useState<Rule[]>([]);
  const [query, search] = useState("");
  const [state, filter] = useState("");
  const [site, select] = useState("");
  const [busy, lock] = useState(false);
  const [error, warn] = useState("");
  async function batch(group: Rule[], action: string) {
    if (
      !confirm(
        t(action) +
          " " +
          group.length +
          " " +
          t("operações de") +
          " " +
          group[0].origin +
          "?",
      )
    )
      return;
    lock(true);
    try {
      await request(endpoint + "/batch", "POST", {
        ids: group.map((r) => r.id),
        action,
      });
      await load();
    } catch (e) {
      warn((e as Error).message);
      lock(false);
    }
  }
  async function load(row?: Rule, remove = false) {
    if (
      row &&
      remove &&
      !window.confirm(
        t("Eliminar a exceção #") +
          row.id +
          " " +
          t("de") +
          " " +
          row.action_name +
          "?",
      )
    )
      return;
    lock(true);
    warn("");
    try {
      if (row)
        await request(
          endpoint + "/" + row.id,
          remove ? "DELETE" : "PATCH",
          remove ? undefined : { active: !row.active },
        );
      const result = await api<Rule[]>(endpoint);
      setRows(result);
      if (!result.some((r) => String(r.site_id) === site)) select("");
    } catch (e) {
      warn((e as Error).message);
    } finally {
      lock(false);
    }
  }
  useEffect(() => {
    if (enabled) void load();
  }, [enabled]);
  if (!enabled)
    return (
      <section>
        {t(
          "Para gerir exceções, configura as chaves do LPA e inicia sessão no painel.",
        )}{" "}
      </section>
    );
  const sites = new Map(rows.map((r) => [r.site_id, r.site_name]));
  const shown = rows.filter(
    (r) =>
      (!site || String(r.site_id) === site) &&
      (!state || String(r.active) === state) &&
      [r.site_name, r.action_name, r.origin, description(r), ...r.field_names]
        .join(" ")
        .toLocaleLowerCase()
        .includes(query.trim().toLocaleLowerCase()),
  );
  const groups = new Map<string, Rule[]>();
  for (const row of shown) {
    const key = row.action_id + "|" + row.origin;
    groups.set(key, [...(groups.get(key) || []), row]);
  }
  return (
    <section className="catalog rules">
      <div className="tools">
        <div className="select">
          <Search />
          <input
            aria-label={t("Pesquisar exceções")}
            placeholder={t("Ação, domínio ou campo")}
            value={query}
            onChange={(e) => search(e.target.value)}
          />
        </div>
        <select
          aria-label={t("Filtrar por site")}
          value={site}
          onChange={(e) => select(e.target.value)}
        >
          <option value="">{t("Todos os sites")}</option>
          {Array.from(sites, ([id, name]) => (
            <option key={id} value={id}>
              {name}
            </option>
          ))}
        </select>
        <select
          aria-label={t("Estado da exceção")}
          value={state}
          onChange={(e) => filter(e.target.value)}
        >
          <option value="">{t("Todos os estados")}</option>
          <option value="true">{t("Ativas")}</option>
          <option value="false">{t("Inativas")}</option>
        </select>
        <button
          className="outline"
          aria-label={t("Atualizar exceções")}
          disabled={busy}
          onClick={() => load()}
        >
          <RefreshCw />
        </button>
      </div>
      {error && <aside role="alert">{error}</aside>}
      {busy && <p role="status">{t("A atualizar…")}</p>}
      {!busy && !error && !shown.length && (
        <p className="empty">
          {rows.length
            ? t("Sem exceções para estes filtros.")
            : t(
                "Quando surgir um pedido elegível, escolhe «Aprovar e adicionar exceção» no painel.",
              )}
        </p>
      )}
      {Array.from(groups, ([key, group]) => (
        <details className="exception-group" key={key} open>
          <summary>
            <b>
              {group[0].site_name} / {group[0].action_name}
            </b>
            <span>{group[0].origin}</span>
            <small>
              {group.length}{" "}
              {group.length === 1 ? t("operação") : t("operações")} ·{" "}
              {group.filter((r) => r.active).length} {t("ativas ·")}{" "}
              {group.reduce((n, r) => n + r.usage_count, 0)}{" "}
              {t("utilizações")}{" "}
            </small>
          </summary>
          {group.length > 1 && (
            <div className="commands">
              {["Ativar", "Desativar", "Eliminar"].map((action) => (
                <button
                  key={action}
                  className="outline"
                  disabled={busy}
                  onClick={() => batch(group, action)}
                >
                  {t(action)} {t("grupo (")}
                  {group.length})
                </button>
              ))}
            </div>
          )}
          {group.map((r) => (
            <article key={r.id}>
              <div className="entry">
                <b>
                  #{r.id} · {r.site_name} / {r.action_name}
                </b>{" "}
                <span className={r.active ? "enabled" : ""}>
                  {r.active ? t("Ativa") : t("Inativa")}
                </span>
                <p>
                  {r.origin} · {description(r)}
                </p>
                <details>
                  <summary>
                    {t("Detalhes ·")} {r.usage_count}{" "}
                    {r.usage_count === 1 ? t("utilização") : t("utilizações")}
                  </summary>
                  <p>
                    {t("Campos —")} {r.field_names.join(", ")}
                  </p>
                  <p>
                    {t("Criação —")} {date(r.created_at)}
                  </p>
                  <p>
                    {t("Última utilização —")} {date(r.last_used_at)}
                  </p>
                  <p>
                    {t(
                      "Válida para todos os caminhos deste domínio e para valores diferentes dos mesmos campos.",
                    )}{" "}
                  </p>
                </details>
              </div>
              <div className="commands">
                <button
                  className="outline"
                  disabled={busy}
                  onClick={() => load(r)}
                >
                  <ShieldCheck />
                  {r.active ? t("Desativar") : t("Reativar")}
                </button>
                <button
                  className="outline danger"
                  disabled={busy}
                  onClick={() => load(r, true)}
                  aria-label={t("Eliminar exceção") + " " + r.id}
                >
                  <Trash2 />
                  {t("Eliminar")}{" "}
                </button>
              </div>
            </article>
          ))}
        </details>
      ))}
    </section>
  );
}
