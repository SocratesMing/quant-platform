import sqlite3

con = sqlite3.connect(r"D:\Code\quant-platform\backend\data\quant.db")
tables = [r[0] for r in con.execute("select name from sqlite_master where type='table'")]
print("tables:", tables)
print("strategies:")
for row in con.execute("select id,name,market,symbol,status,latest_version from strategies order by id"):
    print(" ", row)
print("backtest_runs:", con.execute("select count(*) from backtest_runs").fetchone())
for row in con.execute("select id,strategy_id,name,symbol,status from backtest_runs order by id desc limit 8"):
    print(" ", row)
print("strategy_versions:", con.execute("select count(*) from strategy_versions").fetchone())
