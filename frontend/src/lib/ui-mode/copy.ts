import type { UiMode } from '@/lib/ui-mode/types';

/** Короткие строки для кнопок и подсказок (без дублирования API). */
export function addToCartButtonLabel(mode: UiMode, outOfStock: boolean): string {
  if (outOfStock) return 'Нет в наличии';
  return mode === 'svoi' ? 'Забрать как брат' : 'В корзину';
}

export function addToCartAriaLabel(mode: UiMode): string {
  return mode === 'svoi' ? 'Забрать товар (как брат)' : 'Добавить в корзину';
}

export function heroTitle(mode: UiMode): string {
  return mode === 'svoi' ? 'Своим — лучшая техника' : 'Электроника с доставкой';
}

export function heroSubtitle(mode: UiMode): string {
  return mode === 'svoi'
    ? 'Заходи в гости в каталог — всё как для своих.'
    : 'Каталог и акции — всё в одном месте';
}

export function heroCtaLabel(mode: UiMode): string {
  return mode === 'svoi' ? 'За покупками' : 'В каталог';
}

export function benefitsHeading(mode: UiMode): string {
  return mode === 'svoi' ? 'Почему к нам ходят свои' : 'Преимущества';
}

export function benefitsLead(mode: UiMode): string {
  return mode === 'svoi'
    ? 'Без лишней суеты — честно скажем, что к чему.'
    : 'Спокойно покупай — мы отвечаем за качество.';
}

export type BenefitCopy = { id: string; title: string; subtitle: string };

export function benefitsItems(mode: UiMode): BenefitCopy[] {
  // Единые рекламные преимущества компании (оба режима UI).
  return [
    {
      id: 'since',
      title: 'Работаем с 2011 года',
      subtitle: mode === 'svoi' ? 'Давно свои — без сюрпризов.' : 'Опыт и надёжность на рынке электроники.',
    },
    {
      id: 'warranty',
      title: 'Официальная гарантия',
      subtitle: mode === 'svoi' ? 'Как положено — не отмахнёмся.' : 'Гарантийные обязательства на технику.',
    },
    {
      id: 'stores',
      title: '9 магазинов',
      subtitle: mode === 'svoi' ? 'Рядом — заходи в гости.' : 'Сеть точек во Владикавказе и республике.',
    },
    {
      id: 'delivery',
      title: 'Доставка за 1 час',
      subtitle: mode === 'svoi' ? 'Привезём быстро — куда удобно.' : 'Быстрая доставка по городу.',
    },
  ];
}
