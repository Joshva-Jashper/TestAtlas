"""Portfolio-inspired account workspace with compact, accessible task surfaces."""

ACCOUNT_THEME = """
:root{--ink:#201d1b;--muted:#655e56;--line:#ded7cc;--accent:#c83222;
--soft:#f0ece4;--paper:#fffdf8;--mono:ui-monospace,SFMono-Regular,Consolas,monospace}
body{background:#f5f3ee;color:var(--ink)}
.auth-shell{max-width:1180px;margin:40px auto;padding:24px;gap:64px}
.auth-shell .account-intro{background:#24211e;color:#fbf9f4;border-radius:12px;padding:40px;
background-image:linear-gradient(#ffffff05 1px,transparent 1px),
linear-gradient(90deg,#ffffff05 1px,transparent 1px);background-size:32px 32px}
.account-wordmark{color:inherit;font-weight:700;letter-spacing:-.04em}
.atlas-mark{background:#c83222;color:#fffdf8;border-radius:8px;box-shadow:none}
.account-intro h1{color:#fbf9f4;font-size:clamp(38px,4.8vw,60px);line-height:1.02;
letter-spacing:-.06em;margin:40px 0 24px;max-width:10ch}
.account-intro>p:not(.account-wordmark){color:#cbc4b9;line-height:1.8}
.workflow-illustration{background:transparent;border:0;box-shadow:none;margin:28px 0}
.workflow-caption{color:#e6a18a;border-color:#55483c}
.workflow-step{padding:18px 0}.workflow-step+.workflow-step{border-color:#55483c}
.workflow-step>span{background:#382d27;color:#ffb7a3;border-color:#665043}
.workflow-step strong{color:#fbf9f4}.workflow-step small{color:#b9b1a7}
.auth-shell .account-principle{color:#b9b1a7;border-color:#c83222;font-size:12px}
.auth-shell>.panel{border:1px solid var(--line);border-radius:12px;padding:36px;
box-shadow:0 8px 32px #201d1b04;background:var(--paper)}
.auth-shell label{color:#3a342e;font-size:13px;font-weight:600}
.auth-shell input,.auth-shell select{background:var(--paper);border-color:#d6cec1;
border-radius:7px;min-height:46px;color:#201d1b}
.auth-shell input:focus,.auth-shell select:focus{outline:2px solid #c83222;
outline-offset:2px;border-color:#c83222;box-shadow:none}
.auth-shell button{border-radius:7px;transition:background-color 140ms,transform 140ms;
background:#c83222;color:#fffdf8;border-color:#c83222;font-size:13px}
.auth-shell button:hover{background:#a4271a;border-color:#a4271a}
.auth-shell button[type=button]{background:var(--paper);color:#39322b;border-color:#d6cec1}
.auth-shell button[type=button]:hover{background:#ede7dc;border-color:#bcb09e;color:#201d1b}
.auth-shell button:focus-visible,.auth-shell a:focus-visible,.auth-shell summary:focus-visible{
outline:2px solid #c83222;outline-offset:4px}
.auth-shell button:disabled{opacity:.55;cursor:not-allowed}
.auth-shell .password-input>.password-toggle{border:0;background:transparent;box-shadow:none}
.auth-shell a{color:#a4271a}.auth-shell fieldset{border-color:#ded7cc;background:#f5f1e9}
.auth-shell pre{background:#24211e;color:#eee5d7;border:0;border-radius:8px}
.auth-shell .account-note{color:#655e56;line-height:1.75}
body.workspace-open{background:#f5f3ee}
body.workspace-open .auth-shell{display:block;max-width:1580px;margin:0 auto;
padding:24px 32px 48px}
body.workspace-open .account-intro{display:none}
body.workspace-open .auth-shell>.panel{border:0;padding:0;background:transparent;box-shadow:none}
body.workspace-open #account-status{margin:0 0 16px 260px;font-size:11px;color:#655e56}
body.workspace-open #account-status:before{background:#a07a50}
body.workspace-open #personal-workspace{display:grid;grid-template-columns:228px minmax(0,1fr);
grid-template-areas:none;gap:32px;align-items:start;position:relative}
.workspace-sidebar{position:sticky;top:24px;border:1px solid #d8d1c6;border-radius:12px;
background:#ece8df;padding:22px 14px;max-height:calc(100vh - 48px);overflow:auto;
scrollbar-width:thin;min-width:0}
.sidebar-brand{display:flex;align-items:center;gap:10px;padding:2px 10px 22px}
.sidebar-brand strong{font-size:21px;letter-spacing:-.06em;color:#201d1b}
.sidebar-brand small{display:block;margin-top:3px;font:10px var(--mono);color:#71665b}
.qa-symbol{width:34px;height:34px;border-radius:8px;background:#c83222;color:#fffdf8;
display:grid;place-items:center;flex:none;font-size:23px;font-weight:700}
.sidebar-label{font:9px var(--mono);letter-spacing:.08em;color:#74695c;margin:12px 10px}
.workspace-navigation{display:flex;flex-direction:column;position:static;gap:5px;padding:0;
margin:0;background:transparent}
.auth-shell .workspace-navigation button{display:flex;align-items:center;justify-content:flex-start;
text-align:left;gap:10px;margin:0;min-height:46px;width:100%;padding:10px;
background:transparent;color:#51483f;border:1px solid transparent;box-shadow:none;
font-size:12px;white-space:normal}
.auth-shell .workspace-navigation button:not(:disabled):hover{background:#e0d9cc;
border-color:#d1c7b7;color:#201d1b}
.auth-shell .workspace-navigation button[aria-current=step],
.auth-shell .workspace-navigation button[aria-current=step]:hover{background:#c83222;color:#fffdf8;
border-color:#c83222;font-weight:650;opacity:1}
.workspace-navigation button>span{display:grid;place-items:center;width:23px;height:23px;
border:1px solid currentColor;border-radius:5px;font:10px var(--mono);opacity:.75;flex:none}
.sidebar-context{margin:24px 0 18px;border-radius:9px;background:#282420;padding:16px 12px}
.sidebar-context .sidebar-label{color:#c2b5a5;margin:0 0 8px}
.sidebar-context #workflow-context{font:11px/1.9 var(--mono);color:#fff2df;
margin:0;padding:0;max-width:none;overflow-wrap:anywhere;border:0;background:transparent}
.sidebar-hint{font-size:10px;line-height:1.8;color:#b7ac9e;margin:14px 0 0}
.auth-shell .workspace-sidebar #sign-out{position:static;width:100%;margin:0;
background:transparent;border-color:#c7bcae;color:#51483f;font-size:11px}
.workspace-main{min-width:0;display:grid;grid-template-columns:minmax(0,.9fr) minmax(0,1.1fr);
gap:24px;align-items:start;align-content:start}
.workspace-main>*{grid-column:1/-1;min-width:0;margin:0}
.workspace-header{padding:4px 0 0}
.workspace-eyebrow{font:10px var(--mono);letter-spacing:.08em;color:#a4271a;
display:flex;align-items:center;gap:10px;margin:0 0 16px}
.workspace-eyebrow:before{content:'';width:24px;height:2px;background:#c83222}
#workspace-heading{font-size:clamp(30px,3.5vw,52px);font-weight:700;letter-spacing:-.065em;
line-height:1.08;margin:0;color:#201d1b;scroll-margin-top:24px}
.workspace-intro{font-size:13px;color:#655e56;line-height:1.75;max-width:76ch;margin:14px 0 0}
.workspace-metrics{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:0;
border:1px solid #282420;border-radius:10px;background:#282420;overflow:hidden}
.workspace-metrics>div{padding:18px 22px;border-right:1px solid #51483e}
.workspace-metrics>div:last-of-type{border:0}
.workspace-metrics>div>span{font:10px var(--mono);color:#c5b9aa;display:block}
.workspace-metrics strong{display:block;font-size:30px;font-weight:600;line-height:1.1;
letter-spacing:-.04em;color:#fff8ed;margin-top:10px;font-variant-numeric:tabular-nums}
.workspace-metrics>p{grid-column:1/-1;display:flex;align-items:center;gap:8px;margin:0;
padding:10px 22px;background:#342e28;border-top:1px solid #51483e;font-size:10px;color:#d2c5b6}
.qa-dot{width:5px;height:5px;border-radius:50%;background:#ff9e7a;flex:none}
#plan-form,.plan-collection,#plan-inspection,#source-review,#execution-workspace,
#personal-storage,.setup-guide{background:#fffdf8;border:1px solid #ded7cc;
border-radius:10px;padding:26px;box-shadow:0 4px 16px #201d1b02;margin:0}
#plan-form{grid-column:1;border-top:3px solid #c83222}
.plan-collection{grid-column:2}
#personal-workspace[data-view]:not([data-view=library]) #plan-form,
#personal-workspace[data-view]:not([data-view=library]) .plan-collection{display:none}
#personal-storage{order:20;padding:18px 22px}
#personal-storage>summary{font-size:12px;font-weight:600;color:#51483f}
#plan-form h3,.plan-collection h3{font-size:23px;font-weight:650;letter-spacing:-.04em;
color:#201d1b;margin:10px 0}
.workspace-label,.dossier-label{font:9px var(--mono);letter-spacing:.08em;color:#9e402f}
.dossier-label{margin:0 0 14px}.dossier-label:after{background:#ded7cc}
.section-description{font-size:12px;color:#655e56;line-height:1.8;margin:0 0 18px}
.analysis-method,.execution-guide{background:#f3ece0;border:1px solid #e8dece;
border-radius:7px;padding:12px 14px;font-size:11px;color:#6b5645;line-height:1.8;
margin:18px 0}
.analysis-method strong{display:block;color:#a4271a;font:9px var(--mono);margin-bottom:5px}
.plan-empty{border:1px dashed #d3c5b3;border-radius:8px;padding:28px 18px;
color:#74695c;font-size:12px;line-height:1.9;text-align:center;margin-top:18px}
.plan-empty strong{display:block;color:#39322b;font-size:15px;margin-bottom:8px}
#personal-plans{display:grid;gap:12px;padding:0;margin:20px 0 0;list-style:none}
#personal-plans>li{background:#faf7f0;border:1px solid #e0d8cb;border-radius:8px;padding:20px}
#personal-plans>li[data-selected=true]{border-color:#c83222;border-left:3px solid #c83222}
.repository-name{color:#201d1b;font-size:18px;letter-spacing:-.03em;font-weight:600}
.repository-badge{display:inline-block;background:#ebe4d8;color:#675640;font:9px var(--mono);
border-radius:4px;padding:4px 6px;margin-bottom:12px}
.repository-meta{font:9px/1.8 var(--mono);color:#807366;overflow-wrap:anywhere}
.repository-facts{font-size:11px;color:#74695c;border-bottom:1px solid #e4dacc;
margin:12px 0;padding-bottom:14px}
.auth-shell .row-actions{gap:6px}.auth-shell .row-actions button{font-size:11px;min-height:38px}
#source-heading,#execution-heading,#inspection-heading{font-size:28px;font-weight:650;
letter-spacing:-.045em;color:#201d1b;margin:12px 0 20px;scroll-margin-top:28px}
#inspection-status,#source-status,#execution-status{color:#655e56;font-size:12px;
background:#f2eee6;border-radius:6px;padding:12px 14px;line-height:1.8}
#inspection-status:empty,#source-status:empty,#execution-status:empty{display:none}
#inspection-content[aria-busy=true]{opacity:.55;pointer-events:none}
#source-review .source-help{background:#f8f4ec;border:1px solid #e4dacc;
border-radius:7px;padding:12px 14px;font-size:11px;margin:18px 0}
.source-help summary{font-weight:550;color:#675640}.source-help p{line-height:1.8}
.workflow-continue{display:flex;align-items:center;justify-content:space-between;gap:16px;
padding:18px 0 0;margin-top:24px;border-top:1px solid #ded7cc;flex-wrap:wrap}
.workflow-continue p{font-size:12px;color:#74695c;margin:0}
.generation-steps{display:flex;flex-wrap:wrap;gap:7px;list-style:none!important;
padding:0!important;margin:18px 0;counter-reset:stage}
.generation-steps li{display:flex;align-items:center;gap:7px;padding:8px 10px;
border:1px solid #e1d7c9;background:#faf6ee;border-radius:6px;font-size:10px;color:#675640}
.generation-steps li:before{counter-increment:stage;content:counter(stage);display:grid;
place-items:center;width:18px;height:18px;border-radius:50%;background:#ead8cb;
color:#9b3528;font-size:9px}
#ai-proposal-form{background:#fff9ee;border:1px solid #e2c6b0;border-top:3px solid #c83222;
border-radius:8px;padding:22px;max-width:none;margin:22px 0}
#ai-proposal-form h4{font-size:24px;font-weight:600;letter-spacing:-.04em;color:#201d1b;
margin:0 0 12px;scroll-margin-top:24px}
#ai-proposal-form fieldset{border:0;background:transparent;display:grid;
grid-template-columns:repeat(2,minmax(0,1fr));gap:14px 20px;padding:0;margin:18px 0 0}
#ai-proposal-form legend{font-size:12px;font-weight:600;padding:0;color:#675640}
#ai-proposal-form fieldset>p,#ai-proposal-form .model-consent{grid-column:1/-1}
#ai-proposal-form fieldset>label{margin:0;min-width:0}
#ai-proposal-form .model-field{min-width:0}
#ai-proposal-form fieldset input,#ai-proposal-form fieldset select{width:100%}
#ai-setup-note{font-size:12px;background:#f0e4d3;border-left:2px solid #b85e37;
padding:12px 14px;border-radius:0;color:#67503d}
#ai-proposal-form .model-consent{display:flex;align-items:flex-start;gap:8px;
font-size:11px;line-height:1.8}
#ai-proposal-form .model-consent input{width:18px;min-height:18px;flex:none;margin:2px 0}
#ai-proposal-form #generate-proposals{justify-self:start;margin:0;grid-column:1/-1}
.auth-shell #analyze-source,.auth-shell #queue-tests{background:#c83222;color:#fffdf8;
border-color:#c83222}
.auth-shell #analyze-source:hover,.auth-shell #queue-tests:hover{background:#a4271a}
#source-summary:not(:empty),#source-evidence details,.source-case{background:#faf5eb;
border-color:#ded7cc;border-radius:8px}
.setup-guide h3{font-size:28px;letter-spacing:-.04em;color:#201d1b;margin:12px 0}
.setup-guide p,.setup-guide li{font-size:13px;line-height:1.9;color:#655e56}
.setup-guide ol{padding-left:20px;margin:20px 0}
.setup-admission-note{background:#fff2e4;border:1px solid #e8c9a6;
border-left:3px solid #b85e37;border-radius:7px;padding:16px;margin:20px 0}
.setup-admission-note strong{font-size:13px;color:#8a431f}
.setup-admission-note p{font-size:12px;color:#755a43;line-height:1.8;margin:8px 0}
.module-map{background:#f7f2e8;border:1px solid #e2d8c7;border-radius:8px;padding:20px;
margin:22px 0;min-width:0}
.module-map h4{font-size:20px;letter-spacing:-.04em;margin:0 0 10px}
.module-map p,.outcome-chart p{font-size:11px;line-height:1.8;color:#74695c}
.graph-canvas{overflow:auto;max-width:100%;margin:14px 0;scrollbar-width:thin}
.graph-canvas svg{display:block;width:100%;min-width:500px;height:240px}
.graph-canvas:focus-visible{outline:2px solid #c83222;outline-offset:3px}
.map-edge{fill:none;stroke:#d2a18c;stroke-width:2}.map-node{fill:#fffdf8;stroke:#d9c9b5}
.map-root{fill:#282420}.map-title{fill:#39322b;font:600 16px system-ui}
.map-count{fill:#74695c;font:13px system-ui}
.map-root-title{fill:#fff5e5;font:600 17px system-ui}
.map-root-count{fill:#d6c4ab;font:12px system-ui}
#inspection-modules{max-height:520px;overflow:auto;scrollbar-width:thin;
border:1px solid #ded7cc;border-radius:7px;padding:0}
#inspection-modules>li{padding:12px 14px;margin:0;border:0;border-bottom:1px solid #e6ded1}
#inspection-modules .inspection-module>summary{font:11px/1.8 var(--mono);background:transparent}
#inspection-modules .inspection-bar{height:4px;margin:8px 0 6px;background:#eee7dc}
#inspection-modules .inspection-not_run{background:#ad8064}
#inspection-modules>li>p{font-size:10px;line-height:1.8;margin:4px 0;color:#74695c}
.outcome-chart{background:#fffdf8;border:1px solid #ded7cc;border-radius:8px;
padding:18px;margin:20px 0}.outcome-chart h5{font-size:16px;margin:0 0 16px}
.outcome-chart-bar{display:flex;height:12px;border-radius:4px;overflow:hidden;background:#e9e1d4}
.chart-passed{background:#33795b}.chart-failed{background:#bd493b}.chart-skipped{background:#ad9271}
.outcome-chart dl{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:14px;margin:14px 0}
.outcome-chart dt{font-size:11px;text-transform:capitalize;color:#74695c}
.outcome-chart dd{font-size:26px;margin:4px 0 0;font-variant-numeric:tabular-nums}
#execution-result{background:#fcf6ea;border-color:#dcccaf;border-top-color:#c83222}
#repository-url-error{background:#fff0e9;color:#9e3426;border-left:3px solid #c83222;
padding:12px 14px;line-height:1.8;border-radius:5px}
#personal-plans[aria-busy=true]:empty:before{content:'Loading saved repositories…';
font-size:12px;padding:20px;color:#74695c}
@keyframes atlas-enter{from{opacity:0;transform:translateY(7px)}
to{opacity:1;transform:translateY(0)}}
@media(prefers-reduced-motion:no-preference){
.auth-shell>.account-intro,.auth-shell>.panel{animation:atlas-enter 280ms ease-out both}
#source-review:not([hidden]),#plan-inspection:not([hidden]),#execution-workspace:not([hidden]){
animation:atlas-enter 180ms ease-out both}}
@media(max-width:999px){
body.workspace-open .auth-shell{padding:20px}
body.workspace-open #account-status{margin:0 0 14px}
body.workspace-open #personal-workspace{grid-template-columns:minmax(0,1fr);gap:22px}
.workspace-sidebar{position:static;max-height:none;padding:16px}
.sidebar-brand{padding:0 4px 12px}.sidebar-label{margin:8px 4px}
.workspace-navigation{display:grid;grid-template-columns:repeat(3,minmax(0,1fr))}
.sidebar-context{padding:12px;margin:16px 0}.sidebar-hint{display:none}
.auth-shell .workspace-sidebar #sign-out{width:auto;padding:8px 14px}
.workspace-main{gap:20px}
.auth-shell{gap:30px}.auth-shell .account-intro{padding:28px}}
@media(max-width:680px){
.auth-shell{padding:16px;margin:0 auto;gap:20px}.auth-shell>.panel{padding:24px}
body.workspace-open .auth-shell{padding:14px 12px 32px}
.workspace-main{display:flex;flex-direction:column}.workspace-main>*{width:100%}
.workspace-navigation{grid-template-columns:repeat(2,minmax(0,1fr))}
.auth-shell .workspace-navigation button{padding:9px;font-size:11px;gap:8px}
.sidebar-context{margin:14px 0}.workspace-metrics>div{padding:16px 12px}
.workspace-metrics>div>span{font-size:9px;line-height:1.7}
.workspace-metrics strong{font-size:26px}.workspace-metrics>p{padding:10px 12px;line-height:1.8}
.workspace-eyebrow{font-size:9px}#workspace-heading{font-size:36px}
#plan-form,.plan-collection,#plan-inspection,#source-review,#execution-workspace,
.setup-guide{padding:20px}#personal-plans>li{padding:16px}
#source-heading,#execution-heading,#inspection-heading{font-size:25px}
#ai-proposal-form{padding:18px 14px}#ai-proposal-form fieldset{grid-template-columns:minmax(0,1fr)}
.generation-steps{display:grid;grid-template-columns:repeat(2,minmax(0,1fr))}
.generation-steps li{font-size:9px;padding:8px 6px}.module-map{padding:14px}
.auth-shell .account-intro{padding:26px}.account-intro h1{font-size:42px}}
@media(prefers-reduced-motion:reduce){.auth-shell *{animation:none!important;
transition:none!important;scroll-behavior:auto!important}}
"""
