// Styles injected into #officeStage by company.js (labels, bubbles, tooltips).
export const officeStyles = `
    #officeStage{position:relative;overflow:hidden;isolation:isolate;touch-action:none}
    #officeStage>canvas{display:block;width:100%;height:100%;outline:none}
    .office-label-layer{position:absolute;inset:0;pointer-events:none;overflow:hidden;z-index:2}
    .office-person-label{position:absolute;display:inline-flex;align-items:center;justify-content:center;gap:5px;box-sizing:border-box;width:max-content;max-width:92px;height:22px;padding:2px 6px;border:1px solid var(--line);border-radius:3px;background:var(--label-bg);color:var(--label-text);font:600 11px/1.2 var(--mono),system-ui,sans-serif;white-space:nowrap;box-shadow:var(--label-shadow);transform:translate(-50%,-100%);transition:background .15s,border-color .15s;pointer-events:auto;cursor:pointer}
    span.office-person-label{cursor:default}
    .office-person-label:active:not(:disabled){transform:translate(-50%,-100%)}
    .office-person-label strong{display:block;overflow:hidden;text-overflow:ellipsis;max-width:83px;font-weight:500}
    .office-person-label small{display:none}
    .office-task-tooltip{position:fixed;z-index:100;box-sizing:border-box;width:230px;max-width:calc(100vw - 16px);padding:10px 12px;border:0;border-radius:8px;background:var(--panel);color:var(--text);font:13px/1.55 system-ui,sans-serif;box-shadow:0 8px 24px #0004;pointer-events:none;transform:translateX(-50%);overflow:hidden}
    .office-task-tooltip[hidden]{display:none}.office-task-tooltip strong{display:block;font-size:13px;margin-bottom:4px;color:var(--accent)}.office-task-tooltip p{margin:0;white-space:pre-wrap;overflow-wrap:anywhere}
    .office-sleep-label,.office-wait-label,.office-alert-label{
      position:absolute;box-sizing:border-box;transform:translate(-50%,-100%);pointer-events:none;
      background-color:var(--label-bg);color:var(--label-text);box-shadow:var(--label-shadow);
      border-radius:4px;animation:sleepBob 2.2s ease-in-out infinite
    }
    .office-sleep-label::after,.office-wait-label::after,.office-alert-label::after{
      content:"";position:absolute;bottom:-3px;left:50%;width:6px;height:6px;
      transform:translateX(-50%) rotate(45deg);background:var(--label-bg)
    }
    .office-sleep-label{padding:2px 7px;font:italic 650 13px/17px ui-monospace,monospace;letter-spacing:1px}
    .office-wait-label{width:22px;height:22px;color:var(--yellow);border-radius:50%;
      background-image:linear-gradient(currentColor,currentColor),linear-gradient(currentColor,currentColor);
      background-repeat:no-repeat;background-size:2px 7px,6px 2px;background-position:9px 5px,9px 10px}
    .office-alert-label{min-width:22px;padding:0 6px;color:var(--red);text-align:center;font:700 15px/22px ui-monospace,monospace}
    .office-sleep-label[hidden],.office-wait-label[hidden],.office-alert-label[hidden]{display:none}
    @keyframes sleepBob{0%,100%{margin-top:0}50%{margin-top:-3px}}
    @media(prefers-reduced-motion:reduce){.office-sleep-label,.office-wait-label,.office-alert-label{animation:none}}
    .office-person-label[data-busy="true"]{color:var(--label-text);border-left:3px solid var(--green)}
    .office-person-label[data-lifecycle="arriving"]{color:var(--green)}
    .office-person-label[data-lifecycle="leaving"]{color:var(--yellow)}
    .office-person-label.selected,.office-person-label.hovered{background:var(--tint);border-color:var(--accent);color:var(--accent);z-index:5}
    .office-person-label[data-status="error"] small{color:#ffaaa1}
    .office-person-label[data-status="working"] small{color:#8de0c6}
    .office-person-label[data-status="completed"] small{color:#e9d087}
    .office-empty{position:absolute;left:50%;top:9px;bottom:auto;transform:translateX(-50%);max-width:90%;padding:8px 14px;border:0;border-radius:9px;background:var(--label-bg);color:var(--label-text);font:12px/1.6 system-ui;text-align:center;pointer-events:none;z-index:3}
`;
