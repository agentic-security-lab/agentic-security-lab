/*
    Creates the MCP managed identity as a contained
    Microsoft Entra database user.

    MCP gets read/write access to customer data.
    The Agent identity does not receive any SQL permissions.
*/

DECLARE @principal_name SYSNAME = N'agentic-lab-mcp';

DECLARE @client_id UNIQUEIDENTIFIER =
    '__MCP_CLIENT_ID__';

DECLARE @sid VARBINARY(16) =
    CONVERT(VARBINARY(16), @client_id);

IF NOT EXISTS (
    SELECT 1
    FROM sys.database_principals
    WHERE name = @principal_name
)
BEGIN

    DECLARE @sql NVARCHAR(MAX);

    SET @sql =
        N'CREATE USER [' +
        REPLACE(@principal_name, ']', ']]') +
        N'] WITH SID = ' +
        CONVERT(VARCHAR(34), @sid, 1) +
        N', TYPE = E;';

    EXEC(@sql);

END;
GO


ALTER ROLE db_datareader
ADD MEMBER [agentic-lab-mcp];
GO


ALTER ROLE db_datawriter
ADD MEMBER [agentic-lab-mcp];
GO