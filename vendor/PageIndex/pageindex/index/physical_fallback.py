"""Navigation quality can degrade without replacing or truncating source evidence."""


def retain_coarse_navigation(node, error):
    node.update(navigation_status='coarse', navigation_diagnostic=type(error).__name__)
    return node


def has_coarse_navigation(nodes):
    return any(node.get('navigation_status') == 'coarse'
               or has_coarse_navigation(node.get('nodes', [])) for node in nodes)
