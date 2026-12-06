from pkg.repo import save


class Service:
    def __init__(self, repo):
        self.repo = repo

    def create(self, name):
        return save(name)

    def create_via_self(self, name):
        return self.create(name)
