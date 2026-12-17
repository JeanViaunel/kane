-- Seeded global products and aliases (Kreyòl, French, English and common spellings).
-- alias_norm is lowercase with accents removed (see kane/normalize.py: norm_word).
-- Native-speaker review: add spellings sellers actually use during the pilot.

insert into products (canonical, english, default_unit) values
  ('diri','rice','mamit'), ('lwil','oil','boutèy'), ('pwa','beans','mamit'), ('savon','soap','unit'),
  ('bouji','candle','unit'), ('sik','sugar','mamit'), ('farin','flour','mamit'), ('mayi','cornmeal','mamit'),
  ('pitimi','millet','mamit'), ('espageti','spaghetti','pake'), ('lèt','milk','unit'), ('ze','egg','unit'),
  ('pen','bread','unit'), ('dlo','water','unit'), ('kafe','coffee','unit'), ('sèl','salt','unit'),
  ('chabon','charcoal','sak'), ('bannann','plantain','unit'), ('zonyon','onion','unit'), ('aransò','smoked herring','unit'),
  ('mantèg','lard','unit'), ('kleren','clairin','boutèy'), ('kola','soda','boutèy'), ('sigarèt','cigarette','unit'),
  ('kat telefòn','phone card','unit'), ('tomat','tomato','unit'), ('piman','hot pepper','unit'), ('lay','garlic','unit'),
  ('magi','bouillon cube','unit'), ('fig','banana','unit'), ('kasav','cassava bread','unit'), ('manba','peanut butter','unit')
on conflict (canonical) do nothing;

insert into product_aliases (product_id, seller_id, alias_norm, alias_raw, source)
select p.id, null, a.alias_norm, a.alias_raw, 'seeded'
from (values
  ('diri','diri','diri'), ('diri','riz','riz'), ('diri','rice','rice'), ('diri','duri','duri'),
  ('lwil','lwil','lwil'), ('lwil','luil','luil'), ('lwil','luile','luile'), ('lwil','huile','huile'), ('lwil','oil','oil'), ('lwil','lui','lui'),
  ('pwa','pwa','pwa'), ('pwa','haricot','haricot'), ('pwa','haricots','haricots'), ('pwa','beans','beans'), ('pwa','pois','pois'),
  ('savon','savon','savon'), ('savon','soap','soap'), ('savon','savonn','savonn'),
  ('bouji','bouji','bouji'), ('bouji','bougie','bougie'), ('bouji','candle','candle'), ('bouji','bouji limyè','bouji limyè'),
  ('sik','sik','sik'), ('sik','sucre','sucre'), ('sik','sugar','sugar'),
  ('farin','farin','farin'), ('farin','farine','farine'), ('farin','flour','flour'),
  ('mayi','mayi','mayi'), ('mayi','mais','maïs'), ('mayi','mayi moulen','mayi moulen'), ('mayi','cornmeal','cornmeal'), ('mayi','corn','corn'),
  ('pitimi','pitimi','pitimi'), ('pitimi','millet','millet'),
  ('espageti','espageti','espageti'), ('espageti','spaghetti','spaghetti'), ('espageti','spageti','spageti'), ('espageti','espagetti','espagetti'),
  ('lèt','let','lèt'), ('lèt','lait','lait'), ('lèt','milk','milk'),
  ('ze','ze','ze'), ('ze','oeuf','oeuf'), ('ze','oeufs','oeufs'), ('ze','egg','egg'), ('ze','eggs','eggs'),
  ('pen','pen','pen'), ('pen','pain','pain'), ('pen','bread','bread'),
  ('dlo','dlo','dlo'), ('dlo','eau','eau'), ('dlo','water','water'), ('dlo','dlo trete','dlo trete'),
  ('kafe','kafe','kafe'), ('kafe','cafe','café'), ('kafe','coffee','coffee'),
  ('sèl','sel','sèl'), ('sèl','salt','salt'),
  ('chabon','chabon','chabon'), ('chabon','charbon','charbon'), ('chabon','charcoal','charcoal'),
  ('bannann','bannann','bannann'), ('bannann','banan','banan'), ('bannann','banane','banane'), ('bannann','plantain','plantain'),
  ('zonyon','zonyon','zonyon'), ('zonyon','oignon','oignon'), ('zonyon','onion','onion'),
  ('aransò','aranso','aransò'), ('aransò','hareng','hareng'), ('aransò','herring','herring'),
  ('mantèg','manteg','mantèg'), ('mantèg','lard','lard'),
  ('kleren','kleren','kleren'), ('kleren','clairin','clairin'),
  ('kola','kola','kola'), ('kola','cola','cola'), ('kola','soda','soda'),
  ('sigarèt','sigaret','sigarèt'), ('sigarèt','cigarette','cigarette'), ('sigarèt','cigarettes','cigarettes'),
  ('kat telefòn','kat telefon','kat telefòn'), ('kat telefòn','recharge','recharge'), ('kat telefòn','phone card','phone card'),
  ('tomat','tomat','tomat'), ('tomat','tomate','tomate'), ('tomat','tomato','tomato'),
  ('piman','piman','piman'), ('piman','piment','piment'),
  ('lay','lay','lay'), ('lay','ail','ail'), ('lay','garlic','garlic'),
  ('magi','magi','magi'), ('magi','maggi','maggi'), ('magi','bouyon','bouyon'),
  ('fig','fig','fig'), ('fig','banana','banana'),
  ('kasav','kasav','kasav'), ('kasav','cassave','cassave'),
  ('manba','manba','manba'), ('manba','beurre de cacahuete','beurre de cacahuète'), ('manba','peanut butter','peanut butter')
) as a(canonical, alias_norm, alias_raw)
join products p on p.canonical = a.canonical
on conflict do nothing;
