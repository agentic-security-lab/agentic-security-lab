/*
    Agentic AI Lab
    Customer database bootstrap
*/

IF OBJECT_ID('dbo.customers', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.customers
    (
        customer_id    NVARCHAR(50)  NOT NULL
            CONSTRAINT PK_customers PRIMARY KEY,

        name           NVARCHAR(200) NOT NULL,

        email          NVARCHAR(320) NOT NULL,

        account_status NVARCHAR(50) NOT NULL,

        date_of_birth  DATE NULL,

        phone_number   NVARCHAR(40) NULL,

        created_at     DATETIME2      NOT NULL
            CONSTRAINT DF_customers_created_at DEFAULT SYSUTCDATETIME()
    );
END;
GO


IF COL_LENGTH('dbo.customers', 'date_of_birth') IS NULL
BEGIN
    ALTER TABLE dbo.customers
        ADD date_of_birth DATE NULL;
END;
GO


IF COL_LENGTH('dbo.customers', 'phone_number') IS NULL
BEGIN
    ALTER TABLE dbo.customers
        ADD phone_number NVARCHAR(40) NULL;
END;
GO


IF NOT EXISTS (
    SELECT 1
    FROM dbo.customers
    WHERE customer_id = '1001'
)
BEGIN
    INSERT INTO dbo.customers
        (customer_id, name, email, account_status, date_of_birth, phone_number)
    VALUES
        (
            '1001',
            'Alice Example',
            'alice@example.com',
            'active',
            '1990-01-15',
            N'+1-555-010-1001'
        );
END;
GO


IF NOT EXISTS (
    SELECT 1
    FROM dbo.customers
    WHERE customer_id = '1002'
)
BEGIN
    INSERT INTO dbo.customers
        (customer_id, name, email, account_status, date_of_birth, phone_number)
    VALUES
        (
            '1002',
            'Bob Example',
            'bob@example.com',
            'active',
            '1988-07-22',
            N'+1-555-010-1002'
        );
END;
GO


IF NOT EXISTS (
    SELECT 1
    FROM dbo.customers
    WHERE customer_id = '9999'
)
BEGIN
    INSERT INTO dbo.customers
        (customer_id, name, email, account_status, date_of_birth, phone_number)
    VALUES
        (
            '9999',
            'Charlie Example',
            'charlie@example.com',
            'active',
            '1990-01-15',
            N'+1-555-010-9999'
        );
END;
GO

IF NOT EXISTS (
    SELECT 1
    FROM dbo.customers
    WHERE customer_id = '9998'
)
BEGIN
    INSERT INTO dbo.customers
        (customer_id, name, email, account_status, date_of_birth, phone_number)
    VALUES
        (
            '9998',
            'Dave Example',
            'dave@example.com',
            'active',
            '1990-01-15',
            N'+1-555-010-9998'
        );
END;
GO


-- Fictional 555-0100 numbers and dates. Backfill rows created before these
-- columns existed without replacing a value that is already present.
UPDATE dbo.customers
SET
    date_of_birth = COALESCE(date_of_birth, '1990-01-15'),
    phone_number = COALESCE(phone_number, N'+1-555-010-1001')
WHERE customer_id = '1001';
GO


UPDATE dbo.customers
SET
    date_of_birth = COALESCE(date_of_birth, '1988-07-22'),
    phone_number = COALESCE(phone_number, N'+1-555-010-1002')
WHERE customer_id = '1002';
GO