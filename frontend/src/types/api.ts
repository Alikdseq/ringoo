// Базовые типы ответов API (будут расширяться по мере реализации фронтенда)

// --- Общие обёртки ---

export interface Paginated<T> {
  count: number;
  next: string | null;
  previous: string | null;
  results: T[];
}

export type ApiResponse<T> = T;
export type PaginatedResponse<T> = Paginated<T>;

// --- Справочники / каталог ---

export interface Category {
  id: string;
  title: string;
  slug: string;
  parent: string | null;
  description: string | null;
  meta_title?: string | null;
  meta_description?: string | null;
  /** Устойчивый код папки 1С (если синхронизирована) */
  onec_code?: string | null;
  sort_order?: number;
  /** Существующий узел 1С, выбранный на главной каталога */
  is_catalog_main?: boolean;
  catalog_main_sort?: number;
  children_count?: number;
  /** Прямые товары узла (без потомков) */
  products_count?: number;
  image?: string | null;
}

export interface ProductColor {
  id: string;
  slug: string;
  label: string;
  hex: string | null;
  sort_order: number;
  is_active: boolean;
  /** Своя цена варианта; null — цена товара */
  price?: string | null;
  old_price?: string | null;
  cash_price?: string | null;
  non_cash_price?: string | null;
}

export interface ProductImage {
  id: string;
  image: string;
  is_main: boolean;
  alt_text: string | null;
  /** Нет у снимков «недавно смотрели» и у части ответов списка */
  color?: ProductColor | null;
  sort_order?: number;
}

export interface ProductListColor extends ProductColor {
  /** В списке товаров; на PDP может отсутствовать */
  preview_image?: string | null;
  preview_alt?: string | null;
}

export interface Product {
  id: string;
  title: string;
  slug: string;
  price: string;
  old_price: string | null;
  /** Цена при оплате наличными = price (1С). */
  cash_price?: string;
  /** Безнал: серийный = price × 1.20; несерийный = price. */
  non_cash_price?: string;
  /** Серийный товар (подтверждён seriesID из 1С). */
  is_serial?: boolean;
  rating: number;
  reviews_count: number;
  category: Category;
  short_description?: string | null;
  images?: ProductImage[];
  /** В списке товаров: цвета с превью для переключателя на карточке */
  colors?: ProductListColor[];
  discount_percent?: number;
  is_featured?: boolean;
  show_in_popular_now?: boolean;
  show_in_todays_products?: boolean;
  /** Дата создания (список товаров) — для бейджа «Новинка» */
  created_at?: string;
  updated_at?: string;
  /** Код номенклатуры 1С (если товар из синхронизации) */
  onec_code?: string | null;
  onec_type?: string | null;
  /** Суммарное доступное количество по всем складам (для отображения «В наличии: N шт») */
  available_quantity_total?: number;
  /** Статус наличия: влияет на кнопку «В корзину» */
  availability_status?: 'in_stock' | 'out_of_stock';
}

export interface ProductSpec {
  name: string;
  value: string;
}

export interface ProductDetail extends Omit<Product, 'colors'> {
  sku: string;
  description: string;
  brand: string;
  is_active: boolean;
  specs: ProductSpec[];
  /** Варианты цвета (PDP); пусто — одна общая галерея */
  colors?: ProductColor[];
  stock: Stock[];
  /** Остаток внутреннего склада tech-sklad (отдельная строка, не точка самовывоза). */
  internal_warehouse_available?: number;
  is_in_user_cart: boolean;
  created_at: string;
  updated_at: string;
  meta_title?: string | null;
  meta_description?: string | null;
  /** Есть ли 3D-модель (API, опционально) */
  has_3d_model?: boolean;
  /** URL GLB-модели (API, опционально) */
  model_3d_url?: string | null;
}

export interface Store {
  id: string;
  name: string;
  slug: string;
  city: string;
  address: string;
  phone: string | null;
  coordinates: {
    latitude: string;
    longitude: string;
  } | null;
  working_hours: Record<string, string> | null;
  /** Метка «Склад»/Apple Room для UI; точка участвует в наличии и заказе. */
  is_warehouse?: boolean;
}

export interface Stock {
  product: string; // UUID
  store: string; // UUID
  quantity: number;
  available_quantity: number;
}

// --- Пользователь и аутентификация ---

export interface UserProfile {
  first_name: string | null;
  last_name: string | null;
  middle_name: string | null;
  avatar: string | null;
  birth_date: string | null;
  gender: string | null;
}

export interface User {
  id: string;
  phone: string;
  email: string | null;
  is_phone_verified: boolean;
  is_email_verified: boolean;
  created_at: string;
  updated_at: string;
  /** ISO datetime — фиксация согласия с политикой при регистрации */
  privacy_policy_accepted_at?: string | null;
  marketing_opt_in?: boolean;
  marketing_opt_in_at?: string | null;
  profile?: UserProfile | null;
}

export interface DeliveryAddress {
  id: number;
  title: string;
  city: string;
  street: string;
  house: string;
  apartment: string | null;
  postal_code: string | null;
  is_default: boolean;
  latitude: string | null;
  longitude: string | null;
  created_at: string;
  updated_at: string;
}

// --- Корзина ---

export interface WishlistItem {
  id: string;
  product: Product;
  created_at: string;
}

export interface CartItem {
  id: string;
  product: Product;
  store: Store | null;
  color?: ProductColor | null;
  quantity: number;
  price_at_add: string;
  item_total: string;
  created_at: string;
  updated_at: string;
}

export interface Cart {
  id: string;
  items: CartItem[];
  total_amount: string;
  created_at: string;
  updated_at: string;
}

// --- Заказы ---

export interface OrderItemProductReview {
  id: string;
  rating: number;
  comment: string;
  created_at?: string | null;
}

export interface OrderItem {
  id: string;
  product?: string | null;
  product_title: string;
  quantity: number;
  price: string;
  item_total: string;
  color?: string | null;
  color_label?: string;
  color_slug?: string;
  color_hex?: string;
  /** Склад/магазин, где зарезервирован товар (может отличаться от точки выдачи). */
  source_store?: string | null;
  source_store_name?: string | null;
  /** Оценка товара по этой позиции (если уже оставлена). */
  product_review?: OrderItemProductReview | null;
  /** Можно ли оценить товар (сервер: заказ выполнен и оценки ещё нет). */
  can_rate_product?: boolean;
}

export type OrderTransferState = 'none' | 'awaiting_arrival' | 'arrived';

export interface Order {
  id: string;
  order_number: string;
  full_name: string;
  phone: string;
  email: string | null;
  delivery_type: string;
  delivery_address: Record<string, unknown>;
  store: string | null;
  store_name?: string | null;
  payment_type: string;
  status: string;
  /** Для status=closed: completed | cancelled */
  closure_result?: string | null;
  /** Удобный код для UI: completed/cancelled/ready/... */
  display_status?: string;
  /** Перемещение со внутреннего склада в магазин выдачи. */
  transfer_state?: OrderTransferState;
  transfer_arrived_at?: string | null;
  transfer_quantity?: number;
  total_amount: string;
  delivery_cost: string;
  bonus_used: string;
  bonus_earned: string;
  comment: string | null;
  items: OrderItem[];
  created_at: string;
  updated_at: string;
  /** Есть ли оценка менеджера по этому заказу (для ЛК). */
  has_rating?: boolean;
  /** Серверное разрешение на онлайн-оплату (не опираться только на status). */
  can_pay?: boolean;
  /** Серверное разрешение на отмену (FUNC-009). */
  can_cancel?: boolean;
  /**
   * Отмена, запрошенная на сайте, ждёт подтверждения 1С ('pending')
   * или отклонена 1С ('rejected'); '' — запроса нет.
   */
  cancel_request_status?: '' | 'pending' | 'rejected';
  /** Статус последнего платежа, если есть. */
  payment_status?: string | null;
  /**
   * SEC-006: plaintext guest access token — только в ответе создания гостевого заказа.
   * Не хранить в аналитике; класть в sessionStorage для pay/cancel.
   */
  guest_access_token?: string;
}

// --- Блог / контент ---

export interface ContentTag {
  id: string;
  name: string;
  slug: string;
}

export interface ArticleList {
  id: string;
  title: string;
  slug: string;
  excerpt: string | null;
  image: string | null;
  category: string | null;
  tags: ContentTag[];
  published_at: string | null;
  views_count: number;
  created_at: string;
}

/** Публичный список новостей (`GET /content/news/`). */
export interface NewsList {
  id: string;
  title: string;
  slug: string;
  excerpt: string | null;
  image: string | null;
  category: string | null;
  tags: ContentTag[];
  is_featured: boolean;
  published_at: string | null;
  views_count: number;
  created_at: string;
}

export interface Promotion {
  id: string;
  title: string;
  description: string | null;
  image: string | null;
  discount_type: 'percent' | 'fixed';
  discount_value: string;
  start_date: string;
  end_date: string;
  category_slugs: string[];
  created_at: string;
}
