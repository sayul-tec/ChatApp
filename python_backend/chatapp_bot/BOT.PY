import listen, reply

@listen.keyword("hello")
def hello(ctx):
    reply("Hello " + ctx.author_name + "!")
