from pkg.service import Service


def run():
    return Service().create("x")


if __name__ == "__main__":
    run()
