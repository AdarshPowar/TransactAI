-- Empty databases only. Existing databases use their audited baseline.
BEGIN;
CREATE TABLE public.users (
    id uuid PRIMARY KEY, first_name varchar(100) NOT NULL, last_name varchar(100),
    gender varchar(20), email varchar(200) UNIQUE, phone varchar(15) NOT NULL UNIQUE,
    password_hash varchar(255) NOT NULL, created_at timestamptz DEFAULT now()
);
CREATE TABLE public.transactions (
    id uuid PRIMARY KEY, user_id uuid REFERENCES public.users(id), raw_text text NOT NULL,
    clean_text text, amount numeric(12,2), sender_name varchar(100), sender_phone varchar(20),
    receiver_name varchar(255), receiver_phone varchar(20), txn_time timestamp,
    predicted_category varchar(100), confidence numeric(5,3), source varchar(20),
    created_at timestamptz DEFAULT now()
);
CREATE TABLE public.feedback (
    id uuid PRIMARY KEY, message text NOT NULL, clean_text text, amount numeric(12,2),
    receiver_name varchar(255), chosen_category varchar(100) NOT NULL, created_at timestamptz DEFAULT now()
);
CREATE TABLE public.budgets (
    id uuid DEFAULT gen_random_uuid() PRIMARY KEY, year integer NOT NULL, month integer NOT NULL,
    category varchar(100) NOT NULL, amount numeric(12,2) NOT NULL, created_at timestamptz DEFAULT now(),
    UNIQUE (year, month, category)
);
COMMIT;
