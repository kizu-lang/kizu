typedef struct sqlite3 sqlite3;
typedef struct sqlite3_stmt sqlite3_stmt;
typedef int (*Visit)(void *, int, char **, char **);
int sqlite3_open(const char *filename, sqlite3 **out);
int sqlite3_exec(sqlite3 *db, const char *sql, Visit visitor, void *data, char **err);
int sqlite3_bind_text(sqlite3_stmt *stmt, int index, const char *value, int size, void (*destroy)(void *));
int sqlite3_close(sqlite3 *db);
int sqlite3_libversion_number(void);
#define SQLITE_OK 0
#define SQLITE_TRANSIENT ((void (*)(void *))-1)
