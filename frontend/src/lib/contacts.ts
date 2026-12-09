/**
 * Единый источник публичных контактов RINGOO.
 * Менять номер / соцсети только здесь.
 */

export const RINGOO_PHONE_DISPLAY = '+7 918 757-33-33';
/** Для tel: / E.164 без пробелов */
export const RINGOO_PHONE_TEL = '+79187573333';
/** WhatsApp / wa.me — только цифры */
export const RINGOO_WHATSAPP_NUMBER = '79187573333';
export const RINGOO_WHATSAPP_URL = `https://wa.me/${RINGOO_WHATSAPP_NUMBER}`;

export const RINGOO_INSTAGRAM_URL =
  'https://www.instagram.com/ringoo_vladikavkaz_1?fqnt=bHoxdzlqbWQ1MXZ3';
export const RINGOO_INSTAGRAM_LABEL = 'Instagram';

export const RINGOO_TELEGRAM_HANDLE = '@Ringoo_001';
export const RINGOO_TELEGRAM_URL = 'https://t.me/Ringoo_001';
export const RINGOO_TELEGRAM_LABEL = 'Telegram';

export function ringooWhatsAppUrl(text?: string): string {
  if (!text?.trim()) return RINGOO_WHATSAPP_URL;
  return `${RINGOO_WHATSAPP_URL}?text=${encodeURIComponent(text.trim())}`;
}
