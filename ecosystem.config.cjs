// Processus pm2 « shard-api » (npm run pm2:start). pm2 lance scripts/start.sh, et non npm : la colonne « version »
// de pm2 affiche alors celle de package.json, relue à chaque redémarrage.
module.exports = {
  apps: [
    {
      name: "shard-api",
      script: "./scripts/start.sh",
      interpreter: "bash",
      cwd: __dirname,
    },
  ],
};
