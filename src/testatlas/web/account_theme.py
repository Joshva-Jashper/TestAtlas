"""Account-specific visual finish; motion follows the user's accessibility preference."""

ACCOUNT_THEME = """
:root{--ink:#18322c;--muted:#596a64;--line:#dce4dd;--accent:#23694f;--soft:#edf2eb}
body{background:#f5f6f1}
.auth-shell{max-width:1220px;gap:56px;margin:40px auto;padding:24px;align-items:stretch}
.auth-shell .account-intro{background:#19392f;color:#f5f7ef;border-radius:24px;
padding:44px;display:flex;flex-direction:column;justify-content:space-between}
.account-wordmark{color:inherit;font-weight:650;letter-spacing:-.04em}
.atlas-mark{background:#d8f1b6;color:#19392f;box-shadow:none;border-radius:12px}
.account-intro h1{color:inherit;font-size:clamp(38px,4.3vw,60px);line-height:1.05;
letter-spacing:-.055em;margin:44px 0 20px;max-width:9ch}
.account-intro>p:not(.account-wordmark){color:#c8d9d0;font-size:14px;line-height:1.75}
.account-intro .account-principle{color:#b0c7ba!important;margin:24px 0 0;font-size:12px}
.workflow-illustration{background:transparent;border:0;border-radius:0;box-shadow:none;
margin:24px 0 0;max-width:none}
.workflow-caption{color:#b0c7ba;border-color:#3b584a;padding:12px 0;letter-spacing:.14em}
.workflow-step{padding:18px 0;gap:16px}.workflow-step+.workflow-step{border-color:#3b584a}
.workflow-step>span{border:1px solid #5b7768;background:transparent;color:#d8f1b6;
border-radius:50%;width:30px;height:30px;font-size:11px}
.workflow-step strong{color:#edf4e9;font-size:14px;font-weight:500}
.workflow-step small{color:#b0c7ba;line-height:1.5}
.auth-shell>.panel{align-self:center;background:#fff;border:1px solid #dce4dd;
border-radius:20px;padding:36px;box-shadow:0 12px 38px #19392f06}
#account-forms h2{font-size:30px;letter-spacing:-.04em;margin-bottom:24px}
.auth-shell label{font-size:13px;font-weight:550;color:#2d443a}
.auth-shell input,.auth-shell select{border-radius:9px;border-color:#d0dcd2;
background:#fbfcfa;min-height:46px;transition:border-color 150ms,box-shadow 150ms}
.auth-shell input:focus,.auth-shell select:focus{border-color:#23694f;
outline:2px solid #23694f;outline-offset:2px;box-shadow:0 0 0 4px #23694f0b}
.auth-shell button{border-radius:9px;transition:background-color 150ms,
border-color 150ms,box-shadow 150ms,transform 150ms}
.auth-shell button:not(.password-toggle):not(:disabled):hover{transform:translateY(-1px);
box-shadow:0 3px 8px #19392f0b}
.auth-shell button:not(.password-toggle):not(:disabled):active{transform:translateY(0)}
.auth-shell button:focus-visible,.auth-shell a:focus-visible{outline:2px solid #23694f;
outline-offset:3px}
.auth-shell button[type=button]{border-color:#cfdbd1;background:#fff;color:#29493a}
.auth-shell button[type=button]:hover{background:#eef4eb;border-color:#9ab39f;color:#19392f}
.auth-shell .password-input>.password-toggle{background:transparent;border:0;box-shadow:none}
.auth-shell a{color:#23694f}.auth-shell button:hover{background:#1b543e}
.auth-shell fieldset{background:#f6f8f3;border-color:#dce4dd;border-radius:10px}
.auth-shell #queue-tests,.auth-shell #analyze-source{background:#23694f;color:#fff}
.auth-shell #queue-tests:hover,.auth-shell #analyze-source:hover{background:#1b543e}
body.workspace-open .auth-shell{max-width:1440px;padding:0 40px 56px}
body.workspace-open .account-intro{display:flex;flex-direction:row;align-items:center;
justify-content:space-between;border-radius:0;margin:0 -40px 36px;padding:20px 40px;
background:#19392f;border:0;color:#f5f7ef;gap:32px}
body.workspace-open .account-intro>p:not(.account-wordmark){color:#c8d9d0;
font-size:12px;max-width:52ch;line-height:1.6}
body.workspace-open .account-intro .account-principle{display:none}
body.workspace-open .auth-shell>.panel{align-self:auto;padding:0;background:transparent}
body.workspace-open #account-status{font-family:inherit;font-size:12px;color:#596a64;
margin:0 0 22px}
body.workspace-open #account-status:before{background:#718979}
#personal-workspace>h2{font-size:clamp(30px,3vw,42px);letter-spacing:-.045em;font-weight:600}
.workspace-intro{font-size:14px;max-width:70ch;margin:10px 0 24px;line-height:1.7}
.workspace-path{grid-column:1/-1;display:grid;grid-template-columns:repeat(3,minmax(0,1fr));
list-style:none!important;padding:0!important;margin:0 0 28px;border:1px solid #dce4dd;
border-radius:12px;overflow:hidden;background:#fff}
.workspace-path li{display:flex;gap:14px;align-items:center;padding:20px;min-width:0}
.workspace-path li+li{border-left:1px solid #e3e9e1}
.workspace-path .path-number{font:12px var(--mono);color:#476c52;background:#edf4e7;
border-radius:50%;width:32px;height:32px;display:grid;place-items:center;flex:none}
.workspace-path strong{display:block;font-size:13px;font-weight:600;color:#29493a}
.workspace-path small{display:block;font-size:11px;color:#68796c;margin-top:5px;line-height:1.5}
#plan-form,.plan-collection{border:1px solid #dce4dd;border-radius:14px;padding:28px;
box-shadow:0 3px 10px #19392f02;background:#fff}
#plan-form{border-top:1px solid #dce4dd}
.workspace-label{font-size:10px;letter-spacing:.12em;color:#68796c}
#plan-form h3,.plan-collection h3{font-size:21px;letter-spacing:-.035em}
.section-description{line-height:1.75;margin-bottom:18px}
.analysis-method{padding:14px 16px;border-radius:9px;background:#f1f5ed;
font-size:12px;line-height:1.65;color:#526a55;margin:18px 0 20px}
.analysis-method strong{display:block;font-size:10px;letter-spacing:.08em;
text-transform:uppercase;color:#356046;margin-bottom:5px}
.plan-empty{padding:32px 16px;text-align:center;color:#65746b;font-size:13px;
line-height:1.8;border:1px dashed #cfdbcf;border-radius:9px;margin-top:20px}
.plan-empty strong{display:block;color:#29493a;font-size:15px;margin-bottom:6px;font-weight:550}
#personal-plans{gap:16px}
#personal-plans>li{background:#fff;border:1px solid #dce4dd;border-radius:10px;
padding:22px;transition:border-color 160ms,box-shadow 160ms}
#personal-plans>li:hover{border-color:#afc4b0;box-shadow:0 4px 14px #19392f05}
.repository-name{font-size:18px;letter-spacing:-.03em;color:#243c30;margin-bottom:10px}
.repository-badge{color:#47614e;background:#edf3e8;border-radius:5px;font-size:10px}
.repository-meta{color:#728075;font-size:10px;margin:0 0 14px}
.repository-facts{display:flex;flex-wrap:wrap;gap:16px;color:#5b7060;font-size:12px;
padding:0 0 18px;margin:0 0 16px;border-bottom:1px solid #e7ece4}
.auth-shell .row-actions{gap:8px}.auth-shell .row-actions button{min-height:40px;font-size:12px}
#source-review,#execution-workspace,#plan-inspection{border:1px solid #dce4dd;
border-radius:14px;background:#fff;padding:28px;margin-top:28px}
.dossier-label{color:#557659;font-size:10px;letter-spacing:.12em}
.dossier-label:after{background:#e1e8dc}
#source-heading,#execution-heading,#inspection-heading{font-size:28px;letter-spacing:-.04em}
#source-summary:not(:empty),#source-evidence details{background:#f7f9f4;border-color:#dce4dd}
.source-case{border:1px solid #dce4dd;background:#fbfcf9;border-radius:9px}
.auth-shell pre{background:#1e342a;color:#deebd6;border-left:0;border-radius:8px}
#ai-proposal-form{border:1px solid #bbcfb2;background:#f5f9ef;border-radius:12px;
padding:4px 18px 18px;margin:24px 0}
#ai-proposal-form fieldset{background:transparent;border:0;padding:8px 0;margin:14px 0 0}
#ai-proposal-form legend{font-size:17px;font-weight:600;letter-spacing:-.02em;padding:0}
#personal-storage{border-color:#dce4dd;border-radius:12px;padding:20px 24px;background:#fff}
#personal-storage>summary{font-size:14px}
#execution-result{background:#f4f8ef;border-color:#c6d6bc;border-top-color:#23694f}
#repository-url-error{color:#963e32;background:#fff4ef;border-left:3px solid #b45e46;
padding:12px 14px;border-radius:6px;line-height:1.7}
#personal-plans[aria-busy=true]:empty:before{content:"Loading saved plans…";
display:block;padding:24px;color:#68796c;font-size:13px}
@keyframes atlas-enter{from{opacity:0;transform:translateY(10px)}
to{opacity:1;transform:translateY(0)}}
@media(prefers-reduced-motion:no-preference){
.auth-shell>.account-intro,.auth-shell>.panel{animation:atlas-enter 420ms ease-out both}
.auth-shell>.panel{animation-delay:70ms}
#personal-workspace:not([hidden]),#source-review:not([hidden]),
#plan-inspection:not([hidden]),#execution-workspace:not([hidden]){
animation:atlas-enter 260ms ease-out both}
#personal-plans>li{animation:atlas-enter 240ms ease-out both}
#personal-plans>li:nth-child(2){animation-delay:30ms}
#personal-plans>li:nth-child(3){animation-delay:60ms}}

.workspace-navigation{grid-column:1/-1;display:grid;grid-template-columns:repeat(4,minmax(0,1fr));
position:sticky;top:0;z-index:5;gap:8px;background:#f5f6f1;padding:12px 0;margin:0 0 12px}
.auth-shell .workspace-navigation button{margin:0;min-height:56px;justify-content:flex-start;
font-size:13px;padding:12px 16px;gap:12px;border:1px solid #d4dfd3}
.workspace-navigation button>span{font:11px var(--mono);opacity:.7}
.auth-shell .workspace-navigation button[aria-current=step]{background:#19392f;
color:#f5f7ef;border-color:#19392f}
#workflow-context{grid-column:1/-1;margin:0 0 24px;padding:10px 14px;border-left:3px solid #b3c6a7;
background:#edf3e8;overflow-wrap:anywhere;max-width:none}
#plan-creation-status{grid-column:1/-1}
#personal-plans>li[data-selected=true]{border-color:#6f9873;border-left:3px solid #23694f}
#inspection-heading,#source-heading,#execution-heading,#workspace-heading{scroll-margin-top:100px}
.module-map{border:1px solid #dce4dd;border-radius:12px;padding:20px;margin:24px 0;
background:#f8faf5;min-width:0}
.module-map h4{font-size:22px;letter-spacing:-.03em;margin:0 0 10px}
.module-map p,.outcome-chart p{font-size:12px;line-height:1.7;color:#596a64}
.graph-canvas{overflow:auto;max-width:100%;margin:16px 0;scrollbar-width:thin}
.graph-canvas:focus-visible{outline:2px solid #23694f;outline-offset:3px}
.graph-canvas svg{display:block;width:100%;min-width:520px;height:auto}
.map-edge{fill:none;stroke:#a8bfa3;stroke-width:2}
.map-node{fill:#fff;stroke:#cedcc7}.map-root{fill:#19392f}
.map-title{fill:#243f2f;font:600 16px system-ui}
.map-count{fill:#5c715e;font:13px system-ui}
.map-root-title{fill:#f1f6e9;font:600 17px system-ui}
.map-root-count{fill:#c6dcba;font:12px system-ui}
.outcome-chart{background:#fff;padding:18px;border:1px solid #d6e1cd;border-radius:10px;
margin:20px 0}.outcome-chart h5{font-size:16px;margin:0 0 16px}
.outcome-chart-bar{display:flex;height:14px;border-radius:6px;overflow:hidden;background:#edf1e8}
.chart-passed{background:#397959}.chart-failed{background:#aa5146}.chart-skipped{background:#96a18b}
.outcome-chart dl{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:16px;margin:16px 0}
.outcome-chart dt{text-transform:capitalize;font-size:12px;color:#596a64}
.outcome-chart dd{font-size:24px;margin:4px 0 0;font-variant-numeric:tabular-nums}
@media(min-width:1000px){
#personal-workspace{grid-template-areas:'title title' 'intro intro' 'workflow workflow'
'context context' 'notice notice' 'intake library' 'capacity capacity' 'detail detail'}
#workspace-heading{grid-area:title}.workspace-intro{grid-area:intro}
.workspace-navigation{grid-area:workflow}#workflow-context{grid-area:context}
#plan-creation-status{grid-area:notice}#plan-form{grid-area:intake}
.plan-collection{grid-area:library}#personal-storage{grid-area:capacity}
#plan-inspection,#source-review,#execution-workspace{grid-area:detail}
#personal-workspace[data-view]:not([data-view=library]){
grid-template-columns:minmax(280px,.65fr) minmax(0,1.35fr);
grid-template-areas:'title title' 'intro intro' 'workflow workflow' 'context context'
'notice notice' 'library detail' 'capacity capacity'}
#personal-workspace[data-view]:not([data-view=library]) #plan-form{display:none}
#personal-workspace[data-view]:not([data-view=library]) .plan-collection{position:sticky;top:88px}
#personal-workspace[data-view]:not([data-view=library]) #personal-plans{
max-height:65vh;overflow-y:auto;scrollbar-width:thin}
#personal-workspace[data-view]:not([data-view=library]) #source-review,
#personal-workspace[data-view]:not([data-view=library]) #execution-workspace,
#personal-workspace[data-view]:not([data-view=library]) #plan-inspection{margin-top:0}}
@media(max-width:680px){.workspace-navigation{grid-template-columns:repeat(2,minmax(0,1fr));gap:6px}
.auth-shell .workspace-navigation button{font-size:12px;padding:10px;gap:8px;min-height:46px}
#inspection-heading,#source-heading,#execution-heading,#workspace-heading{scroll-margin-top:130px}
.module-map{padding:14px}.outcome-chart{padding:14px}
#personal-workspace[data-view]:not([data-view=library]) #personal-plans{
max-height:280px;overflow:auto}}
@media(prefers-reduced-motion:reduce){.auth-shell *{animation:none!important;
transition:none!important;scroll-behavior:auto!important}}
@media(max-width:999px){.auth-shell{gap:28px}.auth-shell .account-intro{padding:30px}
.workspace-path li{padding:16px;gap:10px}.workspace-path small{font-size:11px}}
@media(max-width:680px){.auth-shell{padding:16px;margin:0 auto;gap:20px}
.auth-shell .account-intro{padding:28px;border-radius:18px}
.account-intro h1{font-size:42px;margin:32px 0 20px}
.auth-shell>.panel{padding:24px;width:100%;border-radius:16px}
.account-intro .account-principle{display:none}
.workflow-step{padding:14px 0}
body.workspace-open .auth-shell{padding:0 16px 32px}
body.workspace-open .account-intro{margin:0 -16px 24px;padding:18px 16px;border-radius:0}
body.workspace-open .account-intro>p:not(.account-wordmark){display:none}
.workspace-path{grid-template-columns:1fr;margin-bottom:20px}
.workspace-path li{padding:14px 16px}
.workspace-path li+li{border-left:0;border-top:1px solid #e3e9e1}
.workspace-path small{margin-top:3px}
#plan-form,.plan-collection,#source-review,#execution-workspace,#plan-inspection{padding:20px}
#personal-plans>li{padding:18px}.collection-heading{gap:12px}
.repository-name{font-size:16px}.repository-facts{gap:12px}
#ai-proposal-form{padding:4px 14px 14px}.analysis-method{padding:12px}
.auth-shell .row-actions button{min-height:44px}
#personal-storage{padding:18px}}
"""
