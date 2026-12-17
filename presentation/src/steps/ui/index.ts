/* ==========================================================================
   UI 步骤总装：uiStepsA（需求部分）+ uiStepsB（核心功能）
   --------------------------------------------------------------------------
   共 12 个 UI 步骤：
     uiStepsA  cover / ui-intro / ui-need / ui-cycle
     uiStepsB  seg-notes / seg-progress / full-notes / full-notes-notice /
               full-notes-gossip / supplement / ask / manim
   steps-3d 的总装配按 [...uiStepsA, ...3d 部分, ...uiStepsB, ...3d 部分] 拼接。
   每个 Step = 演讲者点击一次；settle 幂等，支持深链 / 后退 / G 菜单直达。
   ========================================================================== */
import type { Step } from '../../core/director';
import { makeCoverStep } from './a-cover';
import { makeUiCycleStep, makeUiIntroStep, makeUiNeedStep } from './a-docs';
import { makeSegNotesStep, makeSegProgressStep } from './b-seg';
import {
  makeFullNotesGossipStep,
  makeFullNotesNoticeStep,
  makeFullNotesStep,
  makeSupplementStep,
} from './b-notes';
import { makeAskStep } from './b-ask';
import { makeManimStep } from './b-manim';

/** 需求部分：封面 → Skipper 是什么 → 世界需要 Skipper → 良性循环。 */
export const uiStepsA: Step[] = [
  makeCoverStep(),
  makeUiIntroStep(),
  makeUiNeedStep(),
  makeUiCycleStep(),
];

/** 核心功能：分段笔记 → 进度日志 → 完整笔记（知识/通知/闲话）→ 补充 → 提问 → Manim。 */
export const uiStepsB: Step[] = [
  makeSegNotesStep(),
  makeSegProgressStep(),
  makeFullNotesStep(),
  makeFullNotesNoticeStep(),
  makeFullNotesGossipStep(),
  makeSupplementStep(),
  makeAskStep(),
  makeManimStep(),
];

export const uiStepIds: readonly string[] = [...uiStepsA, ...uiStepsB].map((s) => s.id);
