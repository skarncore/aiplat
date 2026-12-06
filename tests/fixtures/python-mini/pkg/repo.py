from pkg.helpers import normalize


def save(name):
    cleaned = normalize(name)
    return cleaned
