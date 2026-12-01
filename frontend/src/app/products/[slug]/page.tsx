import { notFound } from 'next/navigation';
import { fetchProductDetailServer } from '@/lib/api/services/products.service';
import { JsonLd, breadcrumbJsonLd, productJsonLd } from '@/lib/seo';
import { ProductPageClient } from './ProductPageClient';

interface PageProps {
  params: Promise<{ slug: string }>;
}

export default async function ProductPage({ params }: PageProps) {
  const { slug } = await params;
  const result = await fetchProductDetailServer(slug);

  // Реальный HTTP 404 от API — настоящая страница 404.
  if (result.state === 'not_found') {
    notFound();
  }

  // 429 / 5xx / сеть: не маскируем под 404 — клиент догрузит через /api/v1.
  if (result.state === 'unavailable') {
    return <ProductPageClient slug={slug} />;
  }

  const product = result.product;

  // Явно неактивный товар — настоящий 404.
  if (product.is_active === false) {
    notFound();
  }

  const categorySlug = product.category?.slug;
  const breadcrumbItems = [
    { name: 'Главная', path: '/' },
    { name: 'Каталог', path: '/catalog' },
    ...(product.category
      ? [
          {
            name: product.category.title,
            path: categorySlug ? `/catalog/category/${categorySlug}` : '/catalog',
          },
        ]
      : []),
    { name: product.title, path: `/products/${slug}` },
  ];

  return (
    <>
      <JsonLd data={[productJsonLd(product, slug), breadcrumbJsonLd(breadcrumbItems)]} />
      <ProductPageClient slug={slug} initialProduct={product} />
    </>
  );
}
