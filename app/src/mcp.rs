//! Read-only MCP. An unavailable managed endpoint never falls back to local content.
use crate::*;
use axum::{
    body::to_bytes,
    extract::{Request, State},
    http::StatusCode,
    response::{IntoResponse, Response},
    routing::post,
    Router,
};
use serde_json::json;
use std::{
    env,
    io::{BufRead, Read, Write},
    path::PathBuf,
    sync::Arc,
};

const HINT:&str="BotOrd 工作流规则，只读。先核对 fingerprint，需要时 get_rule；核对定制差异，不自动覆盖。参考资料用 ref_search。";
const MAX: usize = 2_000_000;
pub struct Catalog {
    pub root: PathBuf,
    pub managed: Option<(PathBuf, String)>,
    pub local_skill: bool,
}
impl Catalog {
    pub fn configured() -> Result<Self> {
        let explicit = config_value("ROOT")?;
        // An endpoint and its ledger must come from the same configuration namespace.
        for prefix in ["BOTORD", "RUNNORM"] {
            let set = |suffix: &str| {
                env::var_os(format!("{prefix}_RULE_{suffix}")).is_some_and(|s| !s.is_empty())
            };
            if set("ENDPOINT") != set("LEDGER") {
                return Err(Error::Message("请成对配置同一版本的规则端点和账本。"));
            }
        }
        let endpoint = optional_env("RULE_ENDPOINT")?;
        let ledger = config_value("RULE_LEDGER")?;
        let managed = match (endpoint, ledger) {
            (Some(name), Some(path)) => Some((PathBuf::from(path), name)),
            (None, None) => None,
            _ => {
                return Err(Error::Message(
                    "请同时核对 BOTORD_RULE_ENDPOINT 和 BOTORD_RULE_LEDGER。",
                ))
            }
        };
        let local_skill = explicit.is_none() && managed.is_none();
        let root = if let Some(dir) = explicit {
            PathBuf::from(dir)
        } else {
            rules::root()?
        };
        Ok(Self {
            root,
            managed,
            local_skill,
        })
    }
    fn snapshot(&self) -> Result<Value> {
        match &self.managed {
            Some((path, name)) => releases::published(path, name),
            None => rules::snapshot(&self.root),
        }
    }
    fn skill_names(&self, body: &Value) -> Vec<&'static str> {
        let mut names = rules::LEGACY
            .into_iter()
            .filter(|k| body["entries"].get(k).is_some())
            .collect::<Vec<_>>();
        names.sort_unstable();
        if self.local_skill
            && self.managed.is_none()
            && body["entries"]
                .as_object()
                .is_some_and(|m| m.len() == rules::catalog().len())
        {
            names.push("botord-init");
        }
        names
    }
    fn skill(&self, body: &Value, name: &str) -> Result<String> {
        let name = if name == "runnorm-init" {
            "botord-init"
        } else {
            name
        };
        require(self.skill_names(body).contains(&name))?;
        if name == "botord-init" {
            return Ok(rules::opening(body)?[2].1.clone());
        }
        let &[k, file, _, _, desc] = rules::entry(name)?;
        let item = &body["entries"][k];
        let hash = string(&item["sha256"])?.get(..12).ok_or(Error::Damaged)?;
        Ok(format!("---\nname: {name}\ndescription: {desc}\n---\n\n<!-- 来源：{file}，指纹 {hash} -->\n\n{}",string(&item["text"])?))
    }
    pub fn tool(&self, body: &Value, kind: &str, args: &Value) -> Result<Value> {
        match kind {
            "fingerprint" => {
                keys(args, &[], &[])?;
                let mut v = json!({"total":rules::total(body)?,"applicable":body["applicable"]});
                if let Some(seq) = body.get("seq") {
                    v["seq"] = seq.clone();
                }
                for (k, item) in object(&body["entries"])? {
                    v[k] = json!(string(&item["sha256"])?.get(..12).ok_or(Error::Damaged)?);
                }
                Ok(v)
            }
            "get_rule" => {
                keys(args, &["name"], &[])?;
                let &[name, file, ..] = rules::entry(string(&args["name"])?)?;
                let item = body["entries"].get(name).ok_or(Error::Invalid)?;
                Ok(
                    json!({"name":name,"file":file,"fingerprint":string(&item["sha256"])?.get(..12).ok_or(Error::Damaged)?,"text":item["text"]}),
                )
            }
            "list_rules" => {
                keys(args, &[], &[])?;
                let mut all = Vec::new();
                for (k, v) in object(&body["entries"])? {
                    all.push(json!({"name":k,"file":v["path"],"fingerprint":string(&v["sha256"])?.get(..12).ok_or(Error::Damaged)?,"use":rules::entry(k)?[4]}));
                }
                Ok(Value::Array(all))
            }
            "ref_search" => {
                keys(args, &[], &["query", "tag", "limit"])?;
                require(self.managed.is_none())?;
                sources::search(
                    &self.root,
                    args.get("query").map(string).transpose()?.unwrap_or(""),
                    args.get("tag").map(string).transpose()?.unwrap_or(""),
                    args.get("limit").map(num).transpose()?.unwrap_or(10),
                )
            }
            _ => Err(Error::Invalid),
        }
    }
    fn handle(&self, method: &str, params: &Value) -> Result<Value> {
        match method {
            "initialize" => {
                let requested = params["protocolVersion"].as_str().unwrap_or_default();
                let version = match requested {
                    "2024-11-05" | "2025-03-26" | "2025-06-18" | "2025-11-25" => requested,
                    _ => "2025-11-25",
                };
                Ok(
                    json!({"protocolVersion":version,"capabilities":{"tools":{},"resources":{},"experimental":{"skills":{}}},
                    "serverInfo":{"name":"BotOrd","version":env!("CARGO_PKG_VERSION")},"instructions":HINT}),
                )
            }
            "ping" => Ok(json!({})),
            "tools/list" => {
                let mut tools = Vec::new();
                for (name, desc, props, required) in [
                    ("list_rules", "公开规则目录与指纹", json!({}), json!([])),
                    (
                        "fingerprint",
                        "按旧路径顺序核对规则版本",
                        json!({}),
                        json!([]),
                    ),
                    (
                        "get_rule",
                        "按名称或登记路径只读访问",
                        json!({"name":{"type":"string"}}),
                        json!(["name"]),
                    ),
                    (
                        "ref_search",
                        "按关键词与标签搜索参考资料",
                        json!({"query":{"type":"string"},"tag":{"type":"string"},"limit":{"type":"integer"}}),
                        json!([]),
                    ),
                ] {
                    if name == "ref_search" && self.managed.is_some() {
                        continue;
                    }
                    tools.push(json!({"name":name,"description":desc,"inputSchema":{"type":"object","properties":props,"required":required,"additionalProperties":false},"annotations":{"readOnlyHint":true}}));
                }
                Ok(json!({"tools":tools}))
            }
            "tools/call" => {
                let body = self.snapshot()?;
                let output = self.tool(
                    &body,
                    string(&params["name"])?,
                    params.get("arguments").unwrap_or(&json!({})),
                );
                let is_error = output.is_err();
                let content = output
                    .map(|v| v.to_string())
                    .unwrap_or_else(|_| "未登记、不可用或受限的规则或查询。".into());
                Ok(json!({"content":[{"type":"text","text":content}],"isError":is_error}))
            }
            "skills/list" | "resources/list" => {
                let body = self.snapshot()?;
                let mut resources = Vec::new();
                for name in self.skill_names(&body) {
                    resources.push(json!({"name":name,"uri":format!("skill://{name}/SKILL.md"),"mimeType":"text/markdown",
                        "description":if name=="botord-init"{"BotOrd 本机接入"}else{rules::entry(name)?[4]}}));
                }
                if method == "skills/list" {
                    Ok(json!({"skills":resources}))
                } else {
                    Ok(json!({"resources":resources}))
                }
            }
            "resources/templates/list" => Ok(json!({"resourceTemplates":[]})),
            "resources/read" | "skills/get" => {
                let body = self.snapshot()?;
                let name = if method == "resources/read" {
                    string(&params["uri"])?
                        .strip_prefix("skill://")
                        .and_then(|s| s.strip_suffix("/SKILL.md"))
                        .ok_or(Error::Invalid)?
                } else {
                    string(&params["name"])?
                };
                let content = self.skill(&body, name)?;
                if method == "resources/read" {
                    Ok(
                        json!({"contents":[{"uri":params["uri"],"mimeType":"text/markdown","text":content}]}),
                    )
                } else {
                    Ok(json!({"name":name,"files":{"SKILL.md":content},"content":content}))
                }
            }
            _ => Err(Error::Message("Method not found")),
        }
    }
    pub fn rpc(&self, bytes: &[u8]) -> Option<Value> {
        let error = |id: &Value, code: i32, msg: &str| {
            Some(json!({"jsonrpc":"2.0","id":id,"error":{"code":code,"message":msg}}))
        };
        let Ok(req) = parse_json(bytes) else {
            return error(&Value::Null, -32700, "Parse error");
        };
        let id = &req["id"];
        if req["jsonrpc"] != "2.0"
            || !req["method"].is_string()
            || (!id.is_null() && !id.is_string() && !id.is_i64())
        {
            return error(&Value::Null, -32600, "Invalid request");
        }
        req.get("id")?;
        let method = req["method"].as_str().unwrap_or_default();
        let params = req.get("params").cloned().unwrap_or(json!({}));
        if !params.is_object() {
            return error(id, -32602, "Invalid params");
        }
        match self.handle(method, &params) {
            Ok(mut result) => {
                if params["_meta"]["io.modelcontextprotocol/protocolVersion"] == "2026-07-28" {
                    result["_meta"] = json!({"io.modelcontextprotocol/serverInfo":{"name":"BotOrd","version":env!("CARGO_PKG_VERSION")}});
                }
                Some(json!({"jsonrpc":"2.0","id":id,"result":result}))
            }
            Err(Error::Message("Method not found")) => error(id, -32601, "Method not found"),
            Err(_) => error(id, -32602, "输入或授权范围不可用"),
        }
    }
    fn stdio(&self) -> Result<()> {
        let mut input = std::io::stdin().lock();
        let mut out = std::io::stdout().lock();
        let mut buf = Vec::new();
        loop {
            buf.clear();
            if std::io::Read::by_ref(&mut input)
                .take(MAX as u64 + 1)
                .read_until(b'\n', &mut buf)?
                == 0
            {
                break;
            }
            require(buf.len() <= MAX)?;
            if let Some(reply) = self.rpc(&buf) {
                writeln!(out, "{reply}")?;
                out.flush()?;
            }
        }
        Ok(())
    }
}
struct Host {
    catalog: Catalog,
    host: String,
    token: String,
}
async fn http(State(host): State<Arc<Host>>, request: Request) -> Response {
    let (p, body) = request.into_parts();
    let one = |k: &str| {
        let mut headers = p.headers.get_all(k).iter();
        let value = headers.next()?.to_str().ok()?;
        headers.next().is_none().then_some(value)
    };
    if one("host") != Some(host.host.as_str())
        || p.headers.contains_key("origin")
            && one("origin") != Some(&format!("http://{}", host.host))
    {
        return StatusCode::FORBIDDEN.into_response();
    }
    let supplied = one("authorization").and_then(|s| s.strip_prefix("Bearer "));
    if !supplied.is_some_and(|candidate| sha(candidate) == sha(&host.token)) {
        return StatusCode::UNAUTHORIZED.into_response();
    }
    if !one("content-type").is_some_and(|s| {
        s.split(';')
            .next()
            .is_some_and(|m| m.trim().eq_ignore_ascii_case("application/json"))
    }) {
        return StatusCode::UNSUPPORTED_MEDIA_TYPE.into_response();
    }
    let Ok(Ok(bytes)) =
        tokio::time::timeout(std::time::Duration::from_secs(8), to_bytes(body, MAX)).await
    else {
        return StatusCode::PAYLOAD_TOO_LARGE.into_response();
    };
    let response = tokio::task::spawn_blocking(move || host.catalog.rpc(&bytes)).await;
    match response {
        Ok(Some(reply)) => (
            [
                ("content-type", "application/json"),
                ("cache-control", "no-store"),
            ],
            reply.to_string(),
        )
            .into_response(),
        Ok(None) => StatusCode::ACCEPTED.into_response(),
        Err(_) => StatusCode::INTERNAL_SERVER_ERROR.into_response(),
    }
}
pub async fn run(args: &[String]) -> Result<()> {
    let c = Catalog::configured()?;
    match args {
        [] => c.stdio(),
        [flag] if flag == "--check" => {
            rules::validate_catalog()?;
            let body = c.snapshot()?;
            for (name, row) in object(&body["entries"])? {
                println!(
                    "{name:15} {:20} {}",
                    string(&row["path"])?,
                    &string(&row["sha256"])?[..12]
                );
            }
            println!("applicable {}", string(&body["applicable"])?);
            Ok(())
        }
        [flag, ip, port] if flag == "--http" && ip == "127.0.0.1" => {
            let token = optional_env("MCP_TOKEN")?.ok_or(Error::Message(
                "HTTP 模式需要 BOTORD_MCP_TOKEN；本机直接接入可用标准输入输出。",
            ))?;
            let listener = tokio::net::TcpListener::bind((
                std::net::Ipv4Addr::LOCALHOST,
                port.parse::<u16>().map_err(|_| Error::Invalid)?,
            ))
            .await?;
            let host = listener.local_addr()?.to_string();
            eprintln!("BotOrd 只读规则：http://{host}/mcp");
            let router = Router::new()
                .route("/mcp", post(http))
                .with_state(Arc::new(Host {
                    catalog: c,
                    host,
                    token,
                }));
            axum::serve(listener, router).await?;
            Ok(())
        }
        _ => Err(Error::Message(
            "只接受 mcp-rules、--check 或 --http 127.0.0.1 端口。",
        )),
    }
}
fn optional_env(key: &str) -> Result<Option<String>> {
    let Some(val) = config_value(key)? else {
        return Ok(None);
    };
    let value = val.into_string().map_err(|_| Error::Invalid)?;
    require(value.trim() == value)?;
    Ok(Some(value))
}
