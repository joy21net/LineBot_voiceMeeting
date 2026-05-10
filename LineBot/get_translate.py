import ast

with open('app.py', 'r', encoding='utf-8') as f:
    tree = ast.parse(f.read())
    
for node in ast.walk(tree):
    if isinstance(node, ast.FunctionDef) and node.name == 'translate_text':
        print(ast.unparse(node))
