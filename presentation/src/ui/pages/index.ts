/* ui-pages 组：封面 / 需求大字页 / 老师 PPT / Manim / STT / 复习文稿 / Thanks */
export { createCover, type CoverView } from './cover';
export { createIntroPage, type IntroView } from './intro';
export { createNeedPage, type NeedView } from './need';
export { createCyclePage, type CycleView } from './cycle';
export { createTeacherSlide, drawTeacherSlideToCanvas, type TeacherSlideView } from './teacher-slide';
export { createManimPage, type ManimView } from './manim';
export { createSttPage, type SttOptions, type SttView } from './stt';
export { createReviewDoc, type ReviewDocView } from './review-doc';
export { createThanks, type ThanksView } from './thanks';
export { createNotePage, type NotePage, type NotePageOptions } from './note-page';
export { pageTimeline, EASE, type CountUpSpec } from './anim';
export * from './content';
