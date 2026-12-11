package
{
   import net.wg.gui.lobby.techtree.helpers.NTGraphics;
   
   [Embed(source="/_assets/assets.swf", symbol="symbol53")]
   public dynamic class NationTreeGraphics extends NTGraphics
   {
      
      public function NationTreeGraphics()
      {
         super();
         this.__setProp_levels_NationTreeGraphics_levels_0();
      }
      
      internal function __setProp_levels_NationTreeGraphics_levels_0() : *
      {
         try
         {
            levels["componentInspectorSetting"] = true;
         }
         catch(e:Error)
         {
         }
         levels.UIID = 22282241;
         levels.evenLevelRenderer = "EvenLevelDelimiter";
         levels.oddLevelRenderer = "OddLevelDelimiter";
         try
         {
            levels["componentInspectorSetting"] = false;
         }
         catch(e:Error)
         {
         }
      }
   }
}

