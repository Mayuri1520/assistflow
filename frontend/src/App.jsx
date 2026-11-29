import { useCallback, useEffect, useState } from "react";
import {
  apiRequest,
  getStoredTokens,
  setStoredTokens,
  streamSuggestedReply,
  subscribeOrgEvents,
} from "./api.js";

const QUICK_ACCOUNTS = [
  { label: "Customer (acme)", email: "customer1@acme.test" },
  { label: "Agent 1 (acme)", email: "agent1@acme.test" },
  { label: "Agent 2 (acme)", email: "agent2@acme.test" },
  { label: "Admin (acme)", email: "admin@acme.test" },
  { label: "Agent 1 (globex)", email: "agent1@globex.test" },
];

const NEXT_STATUSES = {
  in_progress: ["waiting_on_customer", "resolved"],
  waiting_on_customer: ["in_progress", "resolved"],
  resolved: ["in_progress", "closed"],
};

function randomKey() {
  return `ui-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
}

export default function App() {
  const [me, setMe] = useState(null);
  const [authLoading, setAuthLoading] = useState(true);
  const [error, setError] = useState("");
  const [tab, setTab] = useState("tickets");

  // Login form
  const [email, setEmail] = useState("agent1@acme.test");
  const [password, setPassword] = useState("Passw0rd!");

  // Tickets state
  const [tickets, setTickets] = useState([]);
  const [nextCursor, setNextCursor] = useState(null);
  const [statusFilter, setStatusFilter] = useState("");
  const [priorityFilter, setPriorityFilter] = useState("");
  const [onlyMine, setOnlyMine] = useState(false);
  const [selectedId, setSelectedId] = useState(null);
  const [selectedTicket, setSelectedTicket] = useState(null);
  const [comments, setComments] = useState([]);
  const [history, setHistory] = useState([]);

  // Create ticket (customer)
  const [subject, setSubject] = useState("");
  const [body, setBody] = useState("");
  const [idemKey, setIdemKey] = useState(randomKey);
  const [createInfo, setCreateInfo] = useState("");

  // Comment & Suggested reply
  const [commentText, setCommentText] = useState("");
  const [replyText, setReplyText] = useState("");
  const [replyMeta, setReplyMeta] = useState(null);
  const [streamingReply, setStreamingReply] = useState(false);

  // Live SSE events (agent/admin)
  const [sseStatus, setSseStatus] = useState("disconnected");
  const [liveEvents, setLiveEvents] = useState([]);

  // KB search & upload
  const [kbQuery, setKbQuery] = useState("refund");
  const [kbResults, setKbResults] = useState([]);
  const [kbTitle, setKbTitle] = useState("");
  const [kbContent, setKbContent] = useState("");
  const [kbCreated, setKbCreated] = useState(null);

  const loadMe = useCallback(async () => {
    const tokens = getStoredTokens();
    if (!tokens?.access_token) {
      setAuthLoading(false);
      return;
    }
    try {
      const user = await apiRequest("/api/v1/me");
      setMe(user);
    } catch {
      setStoredTokens(null);
      setMe(null);
    } finally {
      setAuthLoading(false);
    }
  }, []);

  useEffect(() => {
    loadMe();
  }, [loadMe]);

  const loadTickets = useCallback(
    async (cursor = null) => {
      if (!me) return;
      const params = new URLSearchParams({ limit: "20" });
      if (statusFilter) params.set("status", statusFilter);
      if (priorityFilter) params.set("priority", priorityFilter);
      if (onlyMine && me.role === "agent") params.set("assignee_id", me.id);
      if (cursor) params.set("cursor", cursor);
      try {
        const data = await apiRequest(`/api/v1/tickets?${params.toString()}`);
        setTickets((prev) => (cursor ? [...prev, ...data.items] : data.items));
        setNextCursor(data.next_cursor);
      } catch (err) {
        setError(err.message);
      }
    },
    [me, statusFilter, priorityFilter, onlyMine]
  );

  const loadTicketDetail = useCallback(async (ticketId) => {
    if (!ticketId) return;
    try {
      const [detail, comm, hist] = await Promise.all([
        apiRequest(`/api/v1/tickets/${ticketId}`),
        apiRequest(`/api/v1/tickets/${ticketId}/comments`),
        apiRequest(`/api/v1/tickets/${ticketId}/history`),
      ]);
      setSelectedTicket(detail);
      setComments(comm.items || []);
      setHistory(hist.items || []);
    } catch (err) {
      setError(err.message);
    }
  }, []);

  useEffect(() => {
    if (me) {
      loadTickets();
    }
  }, [me, loadTickets]);

  useEffect(() => {
    if (selectedId && me) {
      setReplyText("");
      setReplyMeta(null);
      loadTicketDetail(selectedId);
    }
  }, [selectedId, me, loadTicketDetail]);

  // Subscribe to SSE live events for agent/admin
  useEffect(() => {
    if (!me || me.role === "customer") return;
    const unsubscribe = subscribeOrgEvents({
      onStatus: setSseStatus,
      onEvent: (evt) => {
        setLiveEvents((prev) => [
          { ...evt, at: new Date().toLocaleTimeString() },
          ...prev.slice(0, 29),
        ]);
        loadTickets();
        if (evt.payload?.ticket_id && evt.payload.ticket_id === selectedId) {
          loadTicketDetail(selectedId);
        }
      },
    });
    return unsubscribe;
  }, [me, selectedId, loadTickets, loadTicketDetail]);

  async function handleLogin(e) {
    e.preventDefault();
    setError("");
    try {
      const tokens = await apiRequest("/api/v1/auth/login", {
        method: "POST",
        body: JSON.stringify({ email, password }),
      });
      setStoredTokens(tokens);
      const user = await apiRequest("/api/v1/me");
      setMe(user);
      setSelectedId(null);
      setSelectedTicket(null);
      setLiveEvents([]);
      setTab("tickets");
    } catch (err) {
      setError(err.message);
    }
  }

  function handleLogout() {
    setStoredTokens(null);
    setMe(null);
    setTickets([]);
    setSelectedId(null);
    setSelectedTicket(null);
    setSseStatus("disconnected");
  }

  async function handleCreateTicket(e) {
    e.preventDefault();
    setError("");
    setCreateInfo("");
    try {
      const created = await apiRequest("/api/v1/tickets", {
        method: "POST",
        headers: { "Idempotency-Key": idemKey },
        body: JSON.stringify({ subject, body }),
      });
      setCreateInfo(`Ticket ${created.id.slice(0, 8)} returned (status: ${created.status})`);
      await loadTickets();
      setSelectedId(created.id);
    } catch (err) {
      setError(`${err.code || "ERROR"}: ${err.message}`);
    }
  }

  async function handleClaim() {
    if (!selectedTicket) return;
    setError("");
    try {
      const updated = await apiRequest(`/api/v1/tickets/${selectedTicket.id}/claim`, {
        method: "POST",
      });
      setSelectedTicket(updated);
      await Promise.all([loadTickets(), loadTicketDetail(updated.id)]);
    } catch (err) {
      setError(`${err.code || "ERROR"}: ${err.message}`);
    }
  }

  async function handleStatusChange(nextStatus) {
    if (!selectedTicket) return;
    setError("");
    try {
      const updated = await apiRequest(`/api/v1/tickets/${selectedTicket.id}`, {
        method: "PATCH",
        body: JSON.stringify({ status: nextStatus, version: selectedTicket.version }),
      });
      setSelectedTicket(updated);
      await Promise.all([loadTickets(), loadTicketDetail(updated.id)]);
    } catch (err) {
      setError(`${err.code || "ERROR"}: ${err.message}`);
    }
  }

  async function handleAddComment(e) {
    e.preventDefault();
    if (!selectedTicket || !commentText.trim()) return;
    setError("");
    try {
      await apiRequest(`/api/v1/tickets/${selectedTicket.id}/comments`, {
        method: "POST",
        body: JSON.stringify({ body: commentText }),
      });
      setCommentText("");
      await loadTicketDetail(selectedTicket.id);
    } catch (err) {
      setError(`${err.code || "ERROR"}: ${err.message}`);
    }
  }

  async function handleSuggestedReply() {
    if (!selectedTicket) return;
    setError("");
    setReplyText("");
    setReplyMeta(null);
    setStreamingReply(true);
    await streamSuggestedReply(selectedTicket.id, {
      onChunk: (chunk) => setReplyText((prev) => `${prev}${chunk}`),
      onDone: (meta) => {
        setReplyMeta(meta);
        setStreamingReply(false);
      },
      onError: (err) => {
        setError(err.message);
        setStreamingReply(false);
      },
    });
  }

  async function handleKbSearch(e) {
    e.preventDefault();
    if (!kbQuery.trim()) return;
    setError("");
    try {
      const data = await apiRequest(
        `/api/v1/kb/search?q=${encodeURIComponent(kbQuery)}&k=5`
      );
      setKbResults(data.items || []);
    } catch (err) {
      setError(err.message);
    }
  }

  async function handleCreateKbArticle(e) {
    e.preventDefault();
    setError("");
    try {
      const created = await apiRequest("/api/v1/kb/articles", {
        method: "POST",
        body: JSON.stringify({ title: kbTitle, content: kbContent }),
      });
      setKbCreated(created);
      setKbTitle("");
      setKbContent("");
    } catch (err) {
      setError(err.message);
    }
  }

  async function refreshKbStatus() {
    if (!kbCreated?.id) return;
    try {
      const data = await apiRequest(`/api/v1/kb/articles/${kbCreated.id}`);
      setKbCreated(data);
    } catch (err) {
      setError(err.message);
    }
  }

  if (authLoading) {
    return <div className="login-wrap">Loading AssistFlow...</div>;
  }

  if (!me) {
    return (
      <div className="login-wrap">
        <div className="login-card">
          <h1>AssistFlow</h1>
          <p className="subtitle">AI-Powered Multi-Tenant Customer Support</p>

          {error && <div className="error-banner" style={{ margin: "0 0 14px" }}>{error}</div>}

          <form onSubmit={handleLogin}>
            <div className="field">
              <label>Email</label>
              <input
                type="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                required
              />
            </div>
            <div className="field">
              <label>Password</label>
              <input
                type="password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                required
              />
            </div>
            <button className="btn" type="submit" style={{ width: "100%" }}>
              Sign In
            </button>
          </form>

          <div className="quick-users">
            <p>Demo accounts (password: <code>Passw0rd!</code>):</p>
            <div className="chip-row">
              {QUICK_ACCOUNTS.map((acc) => (
                <button
                  key={acc.email}
                  type="button"
                  className="btn btn-secondary btn-sm"
                  onClick={() => {
                    setEmail(acc.email);
                    setPassword("Passw0rd!");
                  }}
                >
                  {acc.label}
                </button>
              ))}
            </div>
          </div>
        </div>
      </div>
    );
  }

  const isStaff = me.role === "agent" || me.role === "admin";

  return (
    <div>
      <header className="topbar">
        <div className="brand">
          <span>AssistFlow</span>
          <span className="badge">{me.role}</span>
        </div>
        <div className="topbar-right">
          {isStaff && (
            <span className={`badge ${sseStatus === "live" ? "live" : ""}`}>
              SSE: {sseStatus}
            </span>
          )}
          <span className="mono" style={{ color: "var(--muted)" }}>
            {me.email}
          </span>
          <button className="btn btn-secondary btn-sm" onClick={handleLogout}>
            Logout
          </button>
        </div>
      </header>

      <nav className="tabs">
        <button
          className={`tab ${tab === "tickets" ? "active" : ""}`}
          onClick={() => setTab("tickets")}
        >
          {me.role === "customer" ? "My Tickets" : "Live Agent Queue"}
        </button>
        {isStaff && (
          <button
            className={`tab ${tab === "kb" ? "active" : ""}`}
            onClick={() => setTab("kb")}
          >
            Knowledge Base (pgvector)
          </button>
        )}
        {isStaff && (
          <button
            className={`tab ${tab === "events" ? "active" : ""}`}
            onClick={() => setTab("events")}
          >
            Live Events ({liveEvents.length})
          </button>
        )}
      </nav>

      {error && (
        <div className="error-banner">
          <span>{error}</span>
          <button className="btn btn-secondary btn-sm" onClick={() => setError("")}>
            Dismiss
          </button>
        </div>
      )}

      {tab === "tickets" && (
        <div className="main-grid">
          <div className="panel">
            {me.role === "customer" && (
              <div style={{ marginBottom: 20 }}>
                <h2>Create Support Ticket</h2>
                <form onSubmit={handleCreateTicket}>
                  <div className="field">
                    <label>Subject</label>
                    <input
                      value={subject}
                      onChange={(e) => setSubject(e.target.value)}
                      placeholder="e.g. Charged twice on invoice"
                      required
                    />
                  </div>
                  <div className="field">
                    <label>Description</label>
                    <textarea
                      rows={3}
                      value={body}
                      onChange={(e) => setBody(e.target.value)}
                      placeholder="Describe your issue..."
                      required
                    />
                  </div>
                  <div className="field">
                    <label>Idempotency-Key</label>
                    <div style={{ display: "flex", gap: 6 }}>
                      <input
                        className="mono"
                        style={{ flex: 1 }}
                        value={idemKey}
                        onChange={(e) => setIdemKey(e.target.value)}
                        required
                      />
                      <button
                        type="button"
                        className="btn btn-secondary btn-sm"
                        onClick={() => setIdemKey(randomKey())}
                      >
                        New Key
                      </button>
                    </div>
                  </div>
                  <button className="btn" type="submit" style={{ width: "100%" }}>
                    Submit Ticket
                  </button>
                </form>
                {createInfo && (
                  <p style={{ color: "var(--green)", fontSize: 13, marginTop: 8 }}>
                    {createInfo}
                  </p>
                )}
              </div>
            )}

            <div
              style={{
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                marginBottom: 10,
              }}
            >
              <h2 style={{ margin: 0 }}>Tickets ({tickets.length})</h2>
              <button
                className="btn btn-secondary btn-sm"
                onClick={() => loadTickets()}
              >
                Refresh
              </button>
            </div>

            <div className="filters">
              <select
                value={statusFilter}
                onChange={(e) => setStatusFilter(e.target.value)}
              >
                <option value="">All statuses</option>
                <option value="open">open</option>
                <option value="in_progress">in_progress</option>
                <option value="waiting_on_customer">waiting_on_customer</option>
                <option value="resolved">resolved</option>
                <option value="closed">closed</option>
              </select>
              <select
                value={priorityFilter}
                onChange={(e) => setPriorityFilter(e.target.value)}
              >
                <option value="">All priorities</option>
                <option value="urgent">urgent</option>
                <option value="high">high</option>
                <option value="medium">medium</option>
                <option value="low">low</option>
              </select>
              {me.role === "agent" && (
                <button
                  type="button"
                  className={`btn btn-sm ${onlyMine ? "" : "btn-secondary"}`}
                  onClick={() => setOnlyMine((v) => !v)}
                >
                  {onlyMine ? "My Claimed ✓" : "My Claimed"}
                </button>
              )}
            </div>

            <div className="ticket-list">
              {tickets.map((t) => (
                <button
                  key={t.id}
                  className={`ticket-item ${selectedId === t.id ? "selected" : ""}`}
                  onClick={() => setSelectedId(t.id)}
                >
                  <div className="ticket-item-title">{t.subject}</div>
                  <div className="meta-row">
                    <span className={`badge ${t.status}`}>{t.status}</span>
                    <span className={`badge ${t.priority}`}>{t.priority}</span>
                    {t.assignee_id ? (
                      <span className={`badge ${t.assignee_id === me.id ? "live" : ""}`}>
                        {t.assignee_id === me.id
                          ? "claimed: me"
                          : `agent: ${t.assignee_id.slice(0, 6)}`}
                      </span>
                    ) : (
                      <span className="badge">unassigned</span>
                    )}
                    {t.triage?.category && (
                      <span className="badge">{t.triage.category}</span>
                    )}
                    {t.sla_breached_at && (
                      <span className="badge breached">SLA breached</span>
                    )}
                  </div>
                </button>
              ))}
              {tickets.length === 0 && (
                <p style={{ color: "var(--muted)", fontSize: 13 }}>No tickets found.</p>
              )}
              {nextCursor && (
                <button
                  className="btn btn-secondary btn-sm"
                  onClick={() => loadTickets(nextCursor)}
                >
                  Load more
                </button>
              )}
            </div>
          </div>

          <div className="panel">
            {!selectedTicket ? (
              <p style={{ color: "var(--muted)" }}>
                Select a ticket from the list to inspect details, claim it, or generate an AI
                suggested reply.
              </p>
            ) : (
              <div>
                <div
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    alignItems: "flex-start",
                    gap: 12,
                  }}
                >
                  <div>
                    <h2 style={{ marginBottom: 6 }}>{selectedTicket.subject}</h2>
                    <div className="meta-row">
                      <span className={`badge ${selectedTicket.status}`}>
                        {selectedTicket.status}
                      </span>
                      <span className={`badge ${selectedTicket.priority}`}>
                        priority: {selectedTicket.priority}
                      </span>
                      <span className="badge">v{selectedTicket.version}</span>
                      {selectedTicket.assignee_id ? (
                        <span
                          className={`badge ${selectedTicket.assignee_id === me.id ? "live" : ""}`}
                        >
                          {selectedTicket.assignee_id === me.id
                            ? "assigned: me"
                            : `assigned: ${selectedTicket.assignee_id.slice(0, 8)}`}
                        </span>
                      ) : (
                        <span className="badge">unassigned</span>
                      )}
                      <span className="mono">{selectedTicket.id.slice(0, 8)}</span>
                    </div>
                  </div>
                  <button
                    className="btn btn-secondary btn-sm"
                    onClick={() => loadTicketDetail(selectedTicket.id)}
                  >
                    Reload
                  </button>
                </div>

                <div className="section-box">
                  <div style={{ whiteSpace: "pre-wrap" }}>{selectedTicket.body}</div>
                </div>

                <div className="section-box">
                  <h3>AI Triage</h3>
                  <div className="meta-row">
                    <span className={`badge ${selectedTicket.triage?.status}`}>
                      triage: {selectedTicket.triage?.status}
                    </span>
                    {selectedTicket.triage?.category && (
                      <span className="badge">category: {selectedTicket.triage.category}</span>
                    )}
                    {selectedTicket.triage?.sentiment && (
                      <span className={`badge ${selectedTicket.triage.sentiment}`}>
                        sentiment: {selectedTicket.triage.sentiment}
                      </span>
                    )}
                    {selectedTicket.triage?.confidence != null && (
                      <span className="badge">
                        confidence: {Math.round(selectedTicket.triage.confidence * 100)}%
                      </span>
                    )}
                  </div>
                  <div className="meta-row" style={{ marginTop: 8 }}>
                    <span>SLA due: {new Date(selectedTicket.sla_due_at).toLocaleString()}</span>
                    {selectedTicket.sla_breached_at && (
                      <span className="badge breached">
                        Breached at {new Date(selectedTicket.sla_breached_at).toLocaleString()}
                      </span>
                    )}
                  </div>
                </div>

                {isStaff && (
                  <div className="actions-row">
                    {me.role === "agent" && selectedTicket.status === "open" && (
                      <button className="btn" onClick={handleClaim}>
                        Claim Ticket
                      </button>
                    )}
                    {(me.role === "admin" || selectedTicket.assignee_id === me.id) &&
                      (NEXT_STATUSES[selectedTicket.status] || []).map((st) => (
                        <button
                          key={st}
                          className="btn btn-secondary"
                          onClick={() => handleStatusChange(st)}
                        >
                          Move to {st}
                        </button>
                      ))}
                    {me.role === "agent" &&
                      selectedTicket.assignee_id &&
                      selectedTicket.assignee_id !== me.id && (
                        <span className="badge">
                          Claimed by another agent ({selectedTicket.assignee_id.slice(0, 8)})
                        </span>
                      )}
                    <button
                      className="btn"
                      onClick={handleSuggestedReply}
                      disabled={streamingReply}
                    >
                      {streamingReply ? "Streaming AI Reply..." : "AI Suggested Reply (SSE)"}
                    </button>
                  </div>
                )}

                {(replyText || streamingReply) && (
                  <div className="section-box">
                    <h3>AI Suggested Reply</h3>
                    <p style={{ margin: "0 0 8px", whiteSpace: "pre-wrap" }}>{replyText}</p>
                    {replyMeta && (
                      <div className="meta-row">
                        <span className="badge">model: {replyMeta.model}</span>
                        <span className="badge">
                          citations: {replyMeta.citations?.length || 0}
                        </span>
                        <button
                          className="btn btn-secondary btn-sm"
                          onClick={() => setCommentText(replyText)}
                        >
                          Copy to Comment
                        </button>
                      </div>
                    )}
                  </div>
                )}

                <div className="section-box">
                  <h3>Comments ({comments.length})</h3>
                  {comments.length === 0 ? (
                    <p style={{ color: "var(--muted)", fontSize: 13, margin: "0 0 10px" }}>
                      No comments yet.
                    </p>
                  ) : (
                    <div style={{ marginBottom: 12 }}>
                      {comments.map((c) => (
                        <div key={c.id} className="comment-item">
                          <div className="meta-row">
                            <span className="badge">
                              {c.author_id === selectedTicket.customer_id
                                ? "customer"
                                : "agent/staff"}
                            </span>
                            <span className="mono">{c.author_id.slice(0, 8)}</span>
                            <span>{new Date(c.created_at).toLocaleString()}</span>
                          </div>
                          <div style={{ marginTop: 4, whiteSpace: "pre-wrap" }}>{c.body}</div>
                        </div>
                      ))}
                    </div>
                  )}
                  <form onSubmit={handleAddComment} style={{ display: "flex", gap: 8 }}>
                    <input
                      style={{ flex: 1 }}
                      value={commentText}
                      onChange={(e) => setCommentText(e.target.value)}
                      placeholder="Write a reply or internal note..."
                    />
                    <button className="btn" type="submit">
                      Send
                    </button>
                  </form>
                </div>

                <div className="section-box">
                  <h3>Audit History ({history.length})</h3>
                  {history.map((h, i) => (
                    <div key={i} className="history-item">
                      <div className="meta-row">
                        <span className="badge">{h.type}</span>
                        <span>{new Date(h.created_at).toLocaleString()}</span>
                      </div>
                      <div className="mono" style={{ color: "var(--muted)", marginTop: 4 }}>
                        {JSON.stringify(h.payload)}
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>
        </div>
      )}

      {tab === "kb" && isStaff && (
        <div className="container-single">
          <div className="panel" style={{ marginBottom: 16 }}>
            <h2>Search Knowledge Base (pgvector)</h2>
            <form onSubmit={handleKbSearch} style={{ display: "flex", gap: 8 }}>
              <input
                style={{ flex: 1 }}
                value={kbQuery}
                onChange={(e) => setKbQuery(e.target.value)}
                placeholder="Search company KB (e.g. refund, shipping, crash)..."
              />
              <button className="btn" type="submit">
                Search
              </button>
            </form>
            <div style={{ marginTop: 12 }}>
              {kbResults.map((item) => (
                <div key={item.chunk_id} className="kb-item">
                  <div className="meta-row">
                    <span className="badge">score: {item.score.toFixed(3)}</span>
                    <span className="mono">article: {item.article_id.slice(0, 8)}</span>
                  </div>
                  <p style={{ margin: "6px 0 0" }}>{item.snippet}</p>
                </div>
              ))}
            </div>
          </div>

          {me.role === "admin" && (
            <div className="panel">
              <h2>Add KB Article (Admin Only)</h2>
              <form onSubmit={handleCreateKbArticle}>
                <div className="field">
                  <label>Title</label>
                  <input
                    value={kbTitle}
                    onChange={(e) => setKbTitle(e.target.value)}
                    placeholder="e.g. Warranty Replacement Policy"
                    required
                  />
                </div>
                <div className="field">
                  <label>Content</label>
                  <textarea
                    rows={4}
                    value={kbContent}
                    onChange={(e) => setKbContent(e.target.value)}
                    placeholder="Enter company documentation to index into pgvector..."
                    required
                  />
                </div>
                <button className="btn" type="submit">
                  Upload & Index in Background
                </button>
              </form>
              {kbCreated && (
                <div className="section-box">
                  <div className="meta-row">
                    <span className={`badge ${kbCreated.status}`}>
                      status: {kbCreated.status}
                    </span>
                    <span className="mono">id: {kbCreated.id}</span>
                    {kbCreated.chunk_count != null && (
                      <span className="badge">chunks: {kbCreated.chunk_count}</span>
                    )}
                    <button
                      className="btn btn-secondary btn-sm"
                      onClick={refreshKbStatus}
                    >
                      Check Status
                    </button>
                  </div>
                </div>
              )}
            </div>
          )}
        </div>
      )}

      {tab === "events" && isStaff && (
        <div className="container-single">
          <div className="panel">
            <div
              style={{
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                marginBottom: 12,
              }}
            >
              <h2 style={{ margin: 0 }}>Real-time Org SSE Events</h2>
              <span className={`badge ${sseStatus === "live" ? "live" : ""}`}>
                {sseStatus}
              </span>
            </div>
            {liveEvents.length === 0 ? (
              <p style={{ color: "var(--muted)", fontSize: 13 }}>
                Listening on <code>/api/v1/events/stream</code>. Create, claim, or update a
                ticket to see real-time events arrive.
              </p>
            ) : (
              liveEvents.map((evt, idx) => (
                <div key={idx} className="event-item">
                  <div className="meta-row">
                    <span className="badge in_progress">{evt.type}</span>
                    <span>{evt.at}</span>
                  </div>
                  <div className="mono" style={{ color: "var(--muted)", marginTop: 4 }}>
                    {JSON.stringify(evt.payload)}
                  </div>
                </div>
              ))
            )}
          </div>
        </div>
      )}
    </div>
  );
}
