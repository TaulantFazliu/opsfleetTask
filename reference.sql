-- Independent benchmark for the fixed Jeans + Sweaters QA identity.
WITH facts AS (
 SELECT o.user_id buyer, o.order_id basket, p.id sku, u.state region, u.country,
        DATE(o.created_at) d, i.sale_price amount
 FROM `bigquery-public-data.thelook_ecommerce.orders` o
 JOIN `bigquery-public-data.thelook_ecommerce.order_items` i USING(order_id,user_id)
 JOIN `bigquery-public-data.thelook_ecommerce.products` p ON i.product_id=p.id
 JOIN `bigquery-public-data.thelook_ecommerce.users` u ON o.user_id=u.id
 WHERE p.category IN ('Jeans','Sweaters') AND i.status='Complete' AND o.status='Complete'
), customers AS (
 SELECT SUM(amount) spend FROM facts GROUP BY buyer
), products AS (
 SELECT sku, SUM(amount) sales FROM facts GROUP BY sku HAVING COUNT(DISTINCT buyer)>=5
 ORDER BY sales DESC, sku LIMIT 2
)
SELECT 'month' kind, FORMAT_DATE('%Y-%m',d) label, SUM(amount) value_usd
FROM facts WHERE EXTRACT(YEAR FROM d)=2025 GROUP BY label HAVING COUNT(DISTINCT buyer)>=5
UNION ALL
SELECT 'state',region,SUM(amount)/COUNT(DISTINCT buyer)
FROM facts WHERE d BETWEEN '2025-01-01' AND '2025-03-31'
 AND country='United States' AND region IN ('California','Texas')
GROUP BY region HAVING COUNT(DISTINCT buyer)>=5
UNION ALL
SELECT 'annual',region,SUM(amount)/COUNT(DISTINCT buyer)
FROM facts WHERE EXTRACT(YEAR FROM d)=2025
 AND country='United States' AND region IN ('California','Texas')
GROUP BY region HAVING COUNT(DISTINCT buyer)>=5
UNION ALL
SELECT 'product',CAST(sku AS STRING),sales FROM products
UNION ALL
SELECT 'customer',CAST(position AS STRING),ROUND(spend)
FROM (
 SELECT spend, ROW_NUMBER() OVER (ORDER BY spend DESC) AS position, COUNT(*) OVER () AS cohort
 FROM customers
)
WHERE cohort>=10 AND position<=10
