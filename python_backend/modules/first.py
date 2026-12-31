"""Example server module - loaded automatically at startup.

Keep MODULE_KEY matching the server's key (default: "chatapp-module-key",
override with the CHATAPP_MODULE_KEY environment variable).
"""
MODULE_KEY = "chatapp-module-key"

bot_checker = input("press value: ")

if bot_checker ==568:
    print("true")

else:
    print("false")
