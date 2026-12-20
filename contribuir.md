# Como contribuir

[MusicDownloads](../README.md) · [Documentação](README.md)

1. No GitHub, crie um fork do `IrlanS0/MusicDownloads` na sua conta. [Criar um fork](https://github.com/IrlanS0/MusicDownloads/fork)
2. Clone o seu fork e crie uma branch para a mudança. Substitua `SEU_USUARIO` pelo seu nome de usuário no GitHub.

   ```bash
   git clone https://github.com/SEU_USUARIO/MusicDownloads.git
   cd MusicDownloads
   git switch -c minha-contribuicao
   ```

3. Faça as alterações e rode os testes em um ambiente virtual com Python 3.11 ou superior.

   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   python -m pip install -e .
   python -m unittest discover -s tests
   ```

4. Adicione ao commit os arquivos que você alterou e envie a branch para o seu fork. Ajuste o caminho e a mensagem do exemplo.

   ```bash
   git add -- caminho/do/arquivo
   git commit -m "Descreve a mudança"
   git push -u origin minha-contribuicao
   ```

5. No GitHub, abra um **pull request** da branch do seu fork para a branch `main` de `IrlanS0/MusicDownloads`. Explique o que mudou, por quê e como você testou. Se houver uma issue relacionada, inclua o número para facilitar a revisão.

## Publicar o site

Edite o site em `docs/` na branch `main`. Depois de integrar as alterações, publique o conteúdo dessa pasta na raiz da `gh-pages`. Comece na `main` atualizada, sem alterações locais. A mesclagem preserva o histórico de edições feitas diretamente na `gh-pages`.

```bash
site=$(git subtree split --prefix=docs main) &&
git fetch origin gh-pages &&
git switch gh-pages &&
git merge --ff-only origin/gh-pages &&
git merge --no-edit "$site" &&
git push origin gh-pages &&
git switch main
```

Quando o deploy terminar, confira o [site do MusicDownloads](https://irlans0.github.io/MusicDownloads/).

## Publicar uma release

Na raiz do repositório, em um ambiente virtual, ajuste a versão em `pyproject.toml`, rode os testes acima e envie o commit à `main`. Para gerar os pacotes e marcar essa revisão, use uma versão que ainda não tenha tag.

```bash
python -m pip install build
versao=$(python -c 'import tomllib; print(tomllib.load(open("pyproject.toml", "rb"))["project"]["version"])')
pacotes=$(mktemp -d)
python -m build --outdir "$pacotes"
git tag -a "v$versao" -m "MusicDownloads $versao"
git push origin "refs/tags/v$versao"
```

Com o GitHub CLI autenticado, crie um rascunho com os dois pacotes e suas somas de verificação. Revise as notas, explique as novidades em português e publique pelo GitHub. [Releases do MusicDownloads](https://github.com/IrlanS0/MusicDownloads/releases)

```bash
(
  cd "$pacotes" || exit 1
  sha256sum *.whl *.tar.gz > SHA256SUMS
  gh release create "v$versao" *.whl *.tar.gz SHA256SUMS \
    --repo IrlanS0/MusicDownloads --verify-tag --draft \
    --title "MusicDownloads $versao" --generate-notes
)
```
