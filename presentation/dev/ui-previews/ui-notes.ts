/* ui-notes 预览：分段笔记 / 完整笔记 / 划词提问。
 * /dev/ui.html?view=notes-seg&state=open
 * /dev/ui.html?view=notes-full&state=summary
 * /dev/ui.html?view=notes-ask&state=answer
 */
import { createAsk } from '../../src/ui/notes/ask';
import { createFullNotes } from '../../src/ui/notes/full-notes';
import { createSegNotes } from '../../src/ui/notes/seg-notes';
import { registerPreview } from '../ui-registry';

function wait(seconds: number): Promise<void> {
  return new Promise((resolve) => {
    window.setTimeout(resolve, seconds * 1000);
  });
}

registerPreview('notes-seg', () => {
  const view = createSegNotes();
  return {
    el: view.el,
    states: {
      start: () => {
        view.settleListEnter();
        view.settleCloseSegment();
      },
      list: () => {
        view.settleListEnter();
        view.settleCloseSegment();
      },
      open: () => {
        view.settleListEnter();
        view.settleOpenSegment(2);
      },
      published: () => {
        view.settleListEnter();
        view.settleOpenSegment(2);
        view.settlePublishSegment(3);
      },
      generating: () => {
        view.settleListEnter();
        view.settleOpenSegment(3);
      },
    },
    play: async () => {
      await view.listEnter().play();
      await wait(0.25);
      await view.openSegment(2).play();
      await wait(0.45);
      await view.publishSegment(3).play();
    },
  };
});

registerPreview('notes-full', () => {
  const view = createFullNotes();
  return {
    el: view.el,
    states: {
      start: () => {
        view.settle('knowledge', 'detail');
      },
      'knowledge-detail': () => {
        view.settle('knowledge', 'detail');
      },
      summary: () => {
        view.settle('knowledge', 'summary');
      },
      notice: () => {
        view.settle('notice', 'summary');
      },
      'notice-detail': () => {
        view.settle('notice', 'detail');
      },
      gossip: () => {
        view.settle('gossip', 'summary');
      },
      'gossip-detail': () => {
        view.settle('gossip', 'detail');
      },
      supplement: () => {
        view.settleScrollToSupplement();
      },
    },
    play: async () => {
      view.settle('knowledge', 'detail');
      await wait(0.4);
      await view.switchCategory('notice').play();
      await wait(0.6);
      await view.switchCategory('gossip').play();
      await wait(0.6);
      await view.switchCategory('knowledge').play();
      await wait(0.45);
      await view.switchMode('summary').play();
      await wait(0.7);
      await view.switchMode('detail').play();
      await wait(0.5);
      await view.scrollToSupplement().play();
    },
  };
});

registerPreview('notes-ask', () => {
  const full = createFullNotes();
  full.settle('knowledge', 'detail');
  const ask = createAsk({ root: full.el });

  const base = (): void => {
    full.settle('knowledge', 'detail');
    ask.settleSelectRange();
  };

  return {
    el: full.el,
    states: {
      start: () => {
        base();
        ask.settleShowSelectionMenu();
      },
      selected: () => {
        base();
        ask.settleShowSelectionMenu();
      },
      hover: () => {
        base();
        ask.settleShowSelectionMenu();
        ask.settleHoverMenuAction('research');
      },
      card: () => {
        base();
        ask.settleShowSelectionMenu();
        ask.settleOpenAskCard('instant');
        ask.settleTypeQuestion('什么是提问功能？');
      },
      typed: () => {
        base();
        ask.settleShowSelectionMenu();
        ask.settleOpenAskCard('instant');
        ask.settleTypeQuestion('什么是提问功能？');
      },
      'answer-collapsed': () => {
        base();
        ask.settleShowSelectionMenu();
        ask.settleOpenAskCard('instant');
        ask.settleTypeQuestion('什么是提问功能？');
        ask.settleSend();
      },
      'mode-menu': () => {
        base();
        ask.settleShowSelectionMenu();
        ask.settleOpenAskCard('instant');
        ask.settleTypeQuestion('什么是提问功能？');
        ask.settleOpenModeMenu();
      },
      answer: () => {
        base();
        ask.settleShowSelectionMenu();
        ask.settleOpenAskCard('instant');
        ask.settleTypeQuestion('什么是提问功能？');
        ask.settleSend();
        ask.settleExpandAnswer();
      },
      'answer-instant': () => {
        base();
        ask.settleShowSelectionMenu();
        ask.settleOpenAskCard('instant');
        ask.settleTypeQuestion('什么是提问功能？');
        ask.settleSend();
        ask.settleExpandAnswer();
      },
      'answer-research': () => {
        base();
        ask.settleShowSelectionMenu();
        ask.settleOpenAskCard('research');
        ask.settleTypeQuestion('什么是提问功能？');
        ask.settleSend();
        ask.settleExpandAnswer();
      },
    },
    play: async () => {
      base();
      await wait(0.35);
      await ask.selectRange().play();
      await wait(0.35);
      await ask.showSelectionMenu().play();
      await wait(0.4);
      await ask.hoverMenuAction('instant').play();
      await wait(0.35);
      await ask.hoverMenuAction('research').play();
      await wait(0.35);
      await ask.clearMenuHover().play();
      await wait(0.15);
      await ask.openAskCard('instant').play();
      await wait(0.3);
      await ask.typeQuestion('什么是提问功能？').play();
      await wait(0.3);
      await ask.send().play();
      await wait(0.9);
      await ask.expandAnswer().play();
    },
  };
});
