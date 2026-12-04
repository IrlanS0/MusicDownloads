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
